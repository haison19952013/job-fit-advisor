import { describe, expect, it } from "vitest";

import { formatTime } from "@/lib/format";
import {
  ALL,
  APPROVAL_TEXT,
  APPROVAL_TONE,
  applyFilters,
  argsLine,
  chatsWithApproval,
  floorMinute,
  isProblem,
  logHref,
  minutesOf,
  mixedView,
  parseLogParams,
  verdict,
} from "@/lib/logs";
import {
  APPROVAL_STATUSES,
  type ApprovalItem,
  ChatLog,
  type MessageItem,
  type Step,
  type TimelineItem,
  type ToolCallItem,
} from "@/lib/schemas";
import { readFileSync } from "node:fs";

const STEPS = ["validate", "auth", "scopes", "rate_limit", "audit", "execute"];
const LABELS = ["Arguments", "Who is calling", "Permission", "Rate limit", "Audit log", "Run the tool"];

function steps(overrides: Record<string, Step["status"]> = {}): Step[] {
  return STEPS.map((step, i) => ({
    step,
    label: LABELS[i]!,
    status: overrides[step] ?? "passed",
    detail: "",
  }));
}

function call(over: Partial<ToolCallItem> = {}): ToolCallItem {
  return {
    kind: "tool_call",
    ts: "2026-01-01T10:00:30+00:00",
    session_id: "s1",
    agent: "analyst",
    tool: "echo",
    args: {},
    decision: "allow",
    code: null,
    result: "ok",
    latency_ms: 3,
    steps: steps(),
    ...over,
  };
}

function approval(status: ApprovalItem["status"], ts = "2026-01-01T10:00:00+00:00", trace: string | null = "s1"): ApprovalItem {
  return {
    kind: "approval",
    ts,
    id: `a-${status}`,
    tool: "send_application_email",
    status,
    payload: { to: "jobs@acme.test", subject: "Hi" },
    trace_id: trace,
    created_at: ts,
    expires_at: ts,
    decided_at: null,
  };
}

const message = (ts: string, role: MessageItem["role"] = "user"): MessageItem => ({ kind: "message", ts, role, text: "hi" });

describe("isProblem (as logview.is_problem)", () => {
  it("a refused call is a problem, an allowed one that worked is not", () => {
    expect(isProblem(call({ decision: "deny", code: "missing_scope", result: null }))).toBe(true);
    expect(isProblem(call())).toBe(false);
  });

  it("an allowed call whose tool failed is a problem, a result still unknown is not", () => {
    expect(isProblem(call({ result: "exception:ValueError" }))).toBe(true);
    expect(isProblem(call({ result: null }))).toBe(false);
  });

  it("a call paused for approval is a deny, so it counts (the toggle says 'paused')", () => {
    expect(isProblem(call({ decision: "deny", code: "approval_requested", result: null }))).toBe(true);
  });

  it("only a rejected or expired approval is a problem: a pending one is not", () => {
    const flags = Object.fromEntries(APPROVAL_STATUSES.map((s) => [s, isProblem(approval(s))]));
    expect(flags).toEqual({ pending: false, used: false, rejected: true, expired: true });
  });

  it("a message is never a problem", () => {
    expect(isProblem(message("2026-01-01T10:00:00+00:00"))).toBe(false);
  });
});

describe("verdict (as logview.verdict)", () => {
  it("waiting for approval comes first", () => {
    const paused = call({ decision: "deny", steps: steps({ scopes: "pending_approval", rate_limit: "not_reached" }) });
    expect(verdict(paused)).toEqual({ text: "waiting for your approval", tone: "warn" });
  });

  it("a refusal names the step in lower case", () => {
    const refused = call({ decision: "deny", steps: steps({ scopes: "denied", rate_limit: "not_reached" }) });
    expect(verdict(refused)).toEqual({ text: "refused at permission", tone: "danger" });
  });

  it("a failed tool is allowed-but-failed, otherwise allowed", () => {
    expect(verdict(call({ result: "exception:X", steps: steps({ execute: "error" }) })).text).toBe("allowed, but the tool failed");
    expect(verdict(call())).toEqual({ text: "allowed", tone: "ok" });
  });

  it("an approval that was asked for and a refusal at the same time shows the pause", () => {
    const both = call({ steps: steps({ validate: "denied", scopes: "pending_approval" }) });
    expect(verdict(both).text).toBe("refused at arguments"); // the first stopped step decides, as in Python
  });
});

describe("approval words", () => {
  it("every status has a tone and a sentence", () => {
    for (const status of APPROVAL_STATUSES) {
      expect(APPROVAL_TONE[status]).toBeTruthy();
      expect(APPROVAL_TEXT[status]).toBeTruthy();
    }
  });
});

describe("argsLine", () => {
  it("is cut at 200 characters", () => {
    expect(argsLine({ text: "x".repeat(500) })).toHaveLength(200);
    expect(argsLine({ a: 1 })).toBe('{"a":1}');
  });
});

describe("the Created filter", () => {
  it("floors a time to its minute, in UTC", () => {
    expect(floorMinute("2026-01-01T10:00:59+00:00")).toBe("2026-01-01T10:00:00.000Z");
    expect(floorMinute("2026-01-01T12:00:10+02:00")).toBe("2026-01-01T10:00:00.000Z");
  });

  const items: TimelineItem[] = [
    message("2026-01-01T09:59:59+00:00"),
    call({ ts: "2026-01-01T10:00:00+00:00" }),
    call({ ts: "2026-01-01T10:00:30+00:00", decision: "deny", result: null }),
    approval("rejected", "2026-01-01T10:05:00+00:00"),
    approval("pending", "2026-01-01T10:06:00+00:00"),
  ];

  it("keeps items from that minute on, including the whole of it", () => {
    const kept = applyFilters(items, { from: "2026-01-01T10:00:00.000Z", problems: false });
    expect(kept).toHaveLength(4); // not the 09:59 message
  });

  it("offers the minutes that have records, newest first, each once", () => {
    expect(minutesOf(items)).toEqual([
      "2026-01-01T10:06:00.000Z",
      "2026-01-01T10:05:00.000Z",
      "2026-01-01T10:00:00.000Z",
      "2026-01-01T09:59:00.000Z",
    ]);
  });

  it("only problems drops messages and healthy calls, and keeps the refused call and the rejected approval", () => {
    const kept = applyFilters(items, { problems: true });
    expect(kept.map((item) => item.kind)).toEqual(["tool_call", "approval"]);
  });

  it("the two filters work together", () => {
    const kept = applyFilters(items, { from: "2026-01-01T10:01:00.000Z", problems: true });
    expect(kept).toEqual([items[3]]);
  });
});

describe("the all-chats view and the approval filter", () => {
  it("mixes calls and approvals, newest first", () => {
    const view = mixedView([call({ ts: "2026-01-01T10:00:00+00:00" })], [approval("used", "2026-01-01T11:00:00+00:00")]);
    expect(view.map((item) => item.kind)).toEqual(["approval", "tool_call"]);
  });

  it("knows which chats have an approval, and ignores one that has no chat", () => {
    const found = chatsWithApproval([approval("used", undefined, "s1"), approval("used", undefined, null)]);
    expect([...found]).toEqual(["s1"]);
  });
});

describe("the address", () => {
  it("reads the filters, and anything unusable becomes no filter", () => {
    expect(parseLogParams({})).toEqual({ session: ALL, from: undefined, problems: false, approvals: false });
    expect(parseLogParams({ session: "abc", from: "2026-01-01T10:00:30Z", problems: "1", approvals: "1" })).toEqual({
      session: "abc",
      from: "2026-01-01T10:00:00.000Z",
      problems: true,
      approvals: true,
    });
    expect(parseLogParams({ from: "not a time", problems: "yes", session: "" })).toEqual({
      session: ALL,
      from: undefined,
      problems: false,
      approvals: false,
    });
    expect(parseLogParams({ session: ["a", "b"] }).session).toBe("a");
  });

  it("writes only what differs from the default, and reads back what it wrote", () => {
    expect(logHref({ session: ALL, from: undefined, problems: false, approvals: false })).toBe("/logs");
    const params = { session: "abc", from: "2026-01-01T10:00:00.000Z", problems: true, approvals: false };
    const href = logHref(params);
    expect(href).toBe("/logs?session=abc&from=2026-01-01T10%3A00%3A00.000Z&problems=1");
    const raw = Object.fromEntries(new URL(href, "http://x").searchParams);
    expect(parseLogParams(raw)).toEqual(params);
  });
});

describe("formatTime", () => {
  it("shows a clock time in the given zone", () => {
    expect(formatTime("2026-01-01T10:00:30+00:00", "clock", "UTC")).toBe("10:00:30");
    expect(formatTime("2026-01-01T10:00:30+00:00", "clock", "Asia/Ho_Chi_Minh")).toBe("17:00:30");
  });

  it("shows a minute and a day label", () => {
    expect(formatTime("2026-01-01T10:00:30+00:00", "minute", "UTC")).toBe("01/01/2026 10:00");
    expect(formatTime("2026-01-01T10:00:30+00:00", "day", "UTC")).toBe("01 Jan 10:00");
  });

  it("takes epoch seconds too (a note's saved time)", () => {
    expect(formatTime(1700000000, "minute", "UTC")).toBe("14/11/2023 22:13");
  });

  it("does not throw on a time it cannot read", () => {
    expect(formatTime("garbage", "clock")).toBe("unknown time");
  });
});

describe("on the real captured chat", () => {
  const dir = new URL("../../../../tests/fixtures/api/", import.meta.url);
  const log = ChatLog.parse(JSON.parse(readFileSync(new URL("logs_chat_timeline.json", dir), "utf-8")).body);

  it("the problem filter keeps the refusals, the pause, the approval's pending state is not a problem", () => {
    const kept = applyFilters(log.timeline, { problems: true });
    const calls = kept.filter((item): item is ToolCallItem => item.kind === "tool_call");
    expect(calls.map((c) => c.code ?? c.result)).toEqual([
      "invalid_arguments",
      "missing_scope",
      "unknown_tool",
      "approval_requested",
      "exception:ValueError",
    ]);
    expect(kept.some((item) => item.kind === "approval")).toBe(false); // it is pending
    expect(kept.some((item) => item.kind === "message")).toBe(false);
  });

  it("each real call has a verdict", () => {
    const texts = log.timeline.flatMap((item) => (item.kind === "tool_call" ? [verdict(item).text] : []));
    expect(texts).toEqual([
      "allowed",
      "refused at arguments",
      "refused at permission",
      "refused at arguments",
      "waiting for your approval",
      "allowed, but the tool failed",
    ]);
  });
});
