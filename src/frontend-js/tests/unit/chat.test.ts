import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";

import type { ChatApi } from "@/lib/browser";
import { ApiProblem } from "@/lib/browser";
import type { AdkEvent } from "@/lib/events";
import { kindOf, stepLabel } from "@/lib/chat/labels";
import { type ChatAction, type ChatState, initialState, isPending, reduce } from "@/lib/chat/reducer";
import { buildReply, NO_ANSWER_AFTER_RESTART, resumedReply } from "@/lib/chat/reply";
import { answerApproval, checkLastTurn, EMPTY_MESSAGE, sendMessage, sentText, shownText } from "@/lib/chat/send";
import { TurnFailed } from "@/lib/sse";

const eventsOf = (name: string) =>
  (JSON.parse(readFileSync(new URL(`../../../../tests/fixtures/events/${name}.json`, import.meta.url), "utf-8")) as {
    events: AdkEvent[];
  }).events;

const call = (name: string) => ({ content: { parts: [{ functionCall: { name, id: "1", args: {} } }] } });
const result = (name: string) => ({ content: { parts: [{ functionResponse: { name, response: {} } }] } });
const said = (text: string) => ({ author: "advisor", content: { parts: [{ text }] } });

describe("which file is the CV", () => {
  it("Auto reads cv, resume or curriculum in the name, in any case", () => {
    expect(kindOf("My_CV.pdf", "auto")).toBe("cv");
    expect(kindOf("RESUME-2026.txt", "auto")).toBe("cv");
    expect(kindOf("curriculum vitae.pdf", "auto")).toBe("cv");
    expect(kindOf("backend-engineer.txt", "auto")).toBe("jd");
  });
  it("an explicit choice wins over the name", () => {
    expect(kindOf("cv.pdf", "jd")).toBe("jd");
    expect(kindOf("posting.txt", "cv")).toBe("cv");
  });
});

describe("step labels", () => {
  it("use the words for known tools and the name for the rest", () => {
    expect(stepLabel("web_search")).toBe("Searching the web (Tavily)");
    expect(stepLabel("some_new_tool")).toBe("some new tool");
  });
  it("do not treat a name from the prototype chain as a known tool", () => {
    expect(stepLabel("constructor")).toBe("constructor");
    expect(stepLabel("__proto__")).toBe("  proto  ");
  });
});

describe("the advisor's reply", () => {
  it("is its last words, with the report, the ranking and the buttons it offered", () => {
    const events = eventsOf("hand_report_and_buttons").map((e) => structuredClone(e));
    const reply = buildReply(events);
    expect(reply.text).toBe("Ranked: Acme first.");
    expect(reply.reportId).toBe("r".repeat(32));
    expect(reply.ranking).toBeUndefined(); // the hand-written ranking is empty
    expect(reply.suggestions).toEqual([{ label: "Research Acme", query: "Research Acme" }]);
  });

  it("keeps a ranking row's job, score and bucket", () => {
    const events = [
      { content: { parts: [{ functionResponse: { name: "score_jobs", response: { report_id: "a".repeat(32), ranking: [{ job: "Backend", jd_file: "x", overall: 71, bucket: "stretch" }] } } }] } },
    ];
    expect(buildReply(events).ranking).toEqual([{ job: "Backend", overall: 71, bucket: "stretch" }]);
  });

  it("ignores a ranking or buttons that are not what the contract says", () => {
    const events = [
      { content: { parts: [{ functionResponse: { name: "score_jobs", response: { ranking: "oops" } } }] } },
      { content: { parts: [{ functionResponse: { name: "suggest_next_steps", response: { steps: [{ label: 1 }] } } }] } },
    ];
    const reply = buildReply(events);
    expect(reply.ranking).toBeUndefined();
    expect(reply.suggestions).toBeUndefined();
  });

  it("falls back in the order: approval notice, model error, no answer", () => {
    expect(buildReply(eventsOf("hand_confirmation_without_a_payload")).text).toMatch(/waiting for your approval/);
    expect(buildReply(eventsOf("hand_model_error_and_no_words")).text).toBe(
      "The model returned no answer (PROHIBITED_CONTENT). Please try again or rephrase.",
    );
    expect(buildReply([]).text).toBe("(no answer)");
  });

  it("names the job an application is for, or says this job", () => {
    expect(buildReply(eventsOf("hand_job_name_for_an_application")).approval).toEqual({ job: "Backend Engineer at Acme", callId: "adk-1", approvalId: "a1" });
    expect(buildReply(eventsOf("hand_confirmation_without_a_payload")).approval).toEqual({ job: "this job", callId: "adk-3", approvalId: null });
  });

  it("a turn found again with nothing in it ended without an answer", () => {
    expect(resumedReply([]).text).toBe(NO_ANSWER_AFTER_RESTART);
    expect(resumedReply([said("done")]).text).toBe("done");
  });
});

describe("the chat state", () => {
  const run = (actions: ChatAction[], from: ChatState = initialState()) => actions.reduce(reduce, from);

  it("lists a tool once, spinning until its result arrives", () => {
    let state = run([{ type: "begin" }, { type: "event", event: call("score_jobs") }]);
    expect(state.live).toEqual([{ tool: "score_jobs", label: stepLabel("score_jobs"), done: false }]);
    state = run([{ type: "event", event: call("score_jobs") }, { type: "event", event: result("score_jobs") }], state);
    expect(state.live).toHaveLength(1);
    expect(state.live[0]?.done).toBe(true);
  });

  it("ignores a result for a tool it never saw start", () => {
    const state = run([{ type: "begin" }, { type: "event", event: result("recall") }]);
    expect(state.live).toEqual([]);
  });

  it("keeps the steps and the time with the reply and frees the page", () => {
    const state = run([
      { type: "begin" },
      { type: "user", text: "hi" },
      { type: "event", event: call("recall") },
      { type: "reply", body: { text: "hello" }, seconds: 3 },
    ]);
    expect(isPending(state)).toBe(false);
    expect(state.live).toEqual([]);
    expect(state.messages.at(-1)).toEqual({ role: "assistant", text: "hello", steps: [{ label: "Looking at your notes" }], seconds: 3 });
  });

  it("a reply found after leaving the page has no steps or time", () => {
    const state = run([{ type: "waiting" }, { type: "reply", body: { text: "late" }, seconds: null }]);
    expect(state.messages).toEqual([{ role: "assistant", text: "late" }]);
    expect(state.phase).toBe("idle");
  });

  it("a failure is a message in the chat and frees the page", () => {
    const state = run([{ type: "begin" }, { type: "fail", text: "Something went wrong: x" }]);
    expect(isPending(state)).toBe(false);
    expect(state.messages).toEqual([{ role: "assistant", text: "Something went wrong: x" }]);
  });

  it("is pending while sending or waiting", () => {
    expect(isPending(run([{ type: "begin" }]))).toBe(true);
    expect(isPending(run([{ type: "waiting" }]))).toBe(true);
  });
});

describe("what is shown and what is sent", () => {
  it("shows the words then one line per file, or a stand-in", () => {
    expect(shownText("score these", ["CV: a.pdf", "job description: b.txt"])).toBe(
      "score these\n\n- attached CV: a.pdf\n- attached job description: b.txt\n",
    );
    expect(shownText("", ["CV: a.pdf"])).toBe("- attached CV: a.pdf\n");
    expect(shownText("", [])).toBe(EMPTY_MESSAGE);
  });
  it("sends the words (or a stand-in) with the attachments marked for the advisor", () => {
    expect(sentText("score these", ["CV: a.pdf"])).toBe("score these\n[attached CV: a.pdf]");
    expect(sentText("", ["CV: a.pdf"])).toBe("I attached files.\n[attached CV: a.pdf]");
    expect(sentText("hi", [])).toBe("hi");
  });
});

function fakeApi(over: Partial<ChatApi> = {}): ChatApi & { log: string[] } {
  const log: string[] = [];
  return {
    log,
    createChat: vi.fn(async () => {
      log.push("create");
      return "a".repeat(32);
    }),
    upload: vi.fn(async (_id, file, kind) => {
      log.push(`upload ${file.name} ${kind}`);
    }),
    stream: vi.fn(async (_id, message, onEvent) => {
      log.push(`stream ${message}`);
      const events = [call("recall"), result("recall"), said("Hello")];
      events.forEach(onEvent);
      return events;
    }),
    lastTurn: vi.fn(async () => ({ running: false, events: [said("Hi again")] })),
    report: vi.fn(async () => "# report"),
    approval: vi.fn(async () => ({ status: "pending" as const, expires_at: "2030-01-01T00:00:00+00:00", draft: null })),
    confirm: vi.fn(async () => ({ text: "done", send: null })),
    ...over,
  };
}

function drive(api: ChatApi, text: string, files: File[], sessionId: string | null = null) {
  const actions: ChatAction[] = [];
  const onSession = vi.fn();
  const ticks = [1000, 4000];
  return sendMessage({
    api,
    sessionId,
    outgoing: { text, files, choice: "auto" },
    dispatch: (a) => actions.push(a),
    onSession,
    now: () => ticks.shift() ?? 4000,
  }).then(() => ({ actions, onSession }));
}

describe("sending a message", () => {
  const cv = new File(["x"], "my-cv.pdf");
  const jd = new File(["y"], "backend.txt");

  it("creates the chat first, then uploads each file, then streams the turn", async () => {
    const api = fakeApi();
    const { actions, onSession } = await drive(api, "score these", [cv, jd]);
    expect(api.log).toEqual([
      "create",
      "upload my-cv.pdf cv",
      "upload backend.txt jd",
      "stream score these\n[attached CV: my-cv.pdf]\n[attached job description: backend.txt]",
    ]);
    expect(onSession).toHaveBeenCalledWith("a".repeat(32));
    expect(actions.map((a) => a.type)).toEqual(["begin", "session", "user", "event", "event", "event", "reply"]);
    expect(actions.at(-1)).toMatchObject({ type: "reply", seconds: 3, body: { text: "Hello" } });
  });

  it("uses the chat it has instead of making another", async () => {
    const api = fakeApi();
    const { onSession } = await drive(api, "hi", [], "b".repeat(32));
    expect(api.createChat).not.toHaveBeenCalled();
    expect(onSession).not.toHaveBeenCalled();
  });

  it("sends a next-step query exactly as given", async () => {
    const api = fakeApi();
    await drive(api, "  Research Acme \n", [], "b".repeat(32));
    expect(api.stream).toHaveBeenCalledWith("b".repeat(32), "  Research Acme \n", expect.any(Function));
  });

  it("an upload that fails ends the send without the user's message", async () => {
    const api = fakeApi({
      upload: vi.fn(async () => {
        throw new ApiProblem("That file is larger than the upload limit.", 413);
      }),
    });
    const { actions } = await drive(api, "hi", [cv]);
    expect(actions.map((a) => a.type)).toEqual(["begin", "session", "fail"]);
    expect(actions.at(-1)).toEqual({ type: "fail", text: "Something went wrong: That file is larger than the upload limit." });
    expect(api.stream).not.toHaveBeenCalled();
  });

  it("a stream that reports an error ends the turn with its code", async () => {
    const api = fakeApi({
      stream: vi.fn(async () => {
        throw new TurnFailed("RuntimeError");
      }),
    });
    const { actions } = await drive(api, "hi", [], "b".repeat(32));
    expect(actions.at(-1)).toEqual({ type: "fail", text: "Something went wrong: the backend failed this turn (RuntimeError)" });
  });

  it("never shows the text of an unexpected error", async () => {
    const api = fakeApi({
      createChat: vi.fn(async () => {
        throw new Error("secret detail: key=abc");
      }),
    });
    const { actions } = await drive(api, "hi", []);
    expect(JSON.stringify(actions)).not.toContain("secret");
  });
});

describe("a turn left running", () => {
  it("reports that it is still running and says nothing yet", async () => {
    const dispatch = vi.fn();
    const api = fakeApi({ lastTurn: vi.fn(async () => ({ running: true, events: [] })) });
    expect(await checkLastTurn(api, "a".repeat(32), dispatch)).toBe(true);
    expect(dispatch).not.toHaveBeenCalled();
  });

  it("shows the answer once it has finished", async () => {
    const dispatch = vi.fn();
    expect(await checkLastTurn(fakeApi(), "a".repeat(32), dispatch)).toBe(false);
    expect(dispatch).toHaveBeenCalledWith({ type: "reply", body: { text: "Hi again" }, seconds: null });
  });

  it("a backend failure ends the wait with a message", async () => {
    const dispatch = vi.fn();
    const api = fakeApi({
      lastTurn: vi.fn(async () => {
        throw new ApiProblem("The server could not be reached.", 0);
      }),
    });
    expect(await checkLastTurn(api, "a".repeat(32), dispatch)).toBe(false);
    expect(dispatch).toHaveBeenCalledWith({ type: "fail", text: "Something went wrong: The server could not be reached." });
  });
});

describe("answering an approval", () => {
  const asked: ChatState = initialState({
    sessionId: "a".repeat(32),
    messages: [{ role: "assistant", text: "Draft ready.", approval: { job: "Acme", callId: "c1", approvalId: "ap1" } }],
  });
  const run = (actions: ChatAction[]) => actions.reduce(reduce, asked);

  it("replaces the card with the advisor's words and frees the page", () => {
    const state = run([{ type: "answering" }, { type: "answered", index: 0, text: "Sent." }]);
    expect(isPending(run([{ type: "answering" }]))).toBe(true);
    expect(isPending(state)).toBe(false);
    expect(state.messages[0]?.approval).toBeUndefined();
    expect(state.messages[0]?.answer).toBe("Sent.");
  });

  it("keeps the card, with the reason, when the answer could not be sent", () => {
    const state = run([{ type: "answering" }, { type: "answer_failed", index: 0, text: "Nope." }]);
    expect(state.messages[0]?.approval).toBeDefined();
    expect(state.messages[0]?.approvalError).toBe("Nope.");
    expect(isPending(state)).toBe(false);
  });

  it("only touches the message it was asked about", () => {
    const two = { ...asked, messages: [...asked.messages, { role: "assistant" as const, text: "later" }] };
    const state = reduce(two, { type: "answered", index: 0, text: "Sent." });
    expect(state.messages[1]).toEqual({ role: "assistant", text: "later" });
  });

  it("sends one answer and reports the result", async () => {
    const actions: ChatAction[] = [];
    const api = fakeApi({ confirm: vi.fn(async () => ({ text: "Sent.", send: null })) });
    await answerApproval(api, "a".repeat(32), 0, "c1", true, (a) => actions.push(a));
    expect(api.confirm).toHaveBeenCalledWith("a".repeat(32), "c1", true);
    expect(actions).toEqual([{ type: "answering" }, { type: "answered", index: 0, text: "Sent." }]);
  });

  it("an empty answer is shown as no answer", async () => {
    const actions: ChatAction[] = [];
    const api = fakeApi({ confirm: vi.fn(async () => ({ text: "", send: null })) });
    await answerApproval(api, "a".repeat(32), 0, "c1", false, (a) => actions.push(a));
    expect(actions.at(-1)).toEqual({ type: "answered", index: 0, text: "(no answer)", outcome: { status: "rejected" } }); // a "no" with no send is a rejection
  });

  it("a failure says what to do and is not retried", async () => {
    const actions: ChatAction[] = [];
    const confirm = vi.fn(async () => {
      throw new ApiProblem("This chat is still answering, or the approval was already answered.", 409);
    });
    await answerApproval(fakeApi({ confirm }), "a".repeat(32), 0, "c1", true, (a) => actions.push(a));
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(actions.at(-1)).toMatchObject({ type: "answer_failed", index: 0 });
    expect(JSON.stringify(actions.at(-1))).toContain("Reload this chat");
  });
});

describe("a refused tool call in the step list", () => {
  const denied = (step: unknown) => ({
    content: {
      parts: [{ functionResponse: { name: "send_application_email", response: { error: "denied_by_harness", step } } }],
    },
  });
  const play = (actions: unknown[]) => actions.reduce<ChatState>((s, a) => reduce(s, a as ChatAction), initialState());
  const refusedWith = (step: unknown) =>
    play([{ type: "begin" }, { type: "event", event: call("send_application_email") }, { type: "event", event: denied(step) }]).live;

  it("is marked with the step that refused it", () => {
    expect(refusedWith("scopes")[0]).toMatchObject({ done: true, refused: "scopes" });
  });
  it("is marked as the harness when the step is not one of the six", () => {
    expect(refusedWith("<b>x</b>")[0]?.refused).toBe("the harness");
    expect(refusedWith(undefined)[0]?.refused).toBe("the harness");
  });
  it("is not marked when the call went through", () => {
    const live = play([{ type: "begin" }, { type: "event", event: call("recall") }, { type: "event", event: result("recall") }]).live;
    expect(live[0]?.refused).toBeUndefined();
  });
  it("is kept with the reply", () => {
    const state = play([
      { type: "begin" },
      { type: "event", event: call("send_application_email") },
      { type: "event", event: denied("auth") },
      { type: "reply", body: { text: "no" }, seconds: 1 },
    ]);
    expect(state.messages[0]?.steps).toEqual([{ label: stepLabel("send_application_email"), refused: "auth" }]);
  });
});
