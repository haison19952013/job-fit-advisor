// @vitest-environment jsdom
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

import { ApprovalCard, clock } from "@/components/chat/approval-card";
import { ChatView } from "@/components/chat/chat-view";
import { ApiProblem, type ChatApi } from "@/lib/browser";
import { publish } from "@/lib/chat/session-store";
import type { AdkEvent } from "@/lib/events";

const ID = "0123456789abcdef0123456789abcdef";
const NOW = Date.parse("2026-12-02T12:00:00Z");
const inSeconds = (s: number) => new Date(NOW + s * 1000).toISOString();

const draft = { to: "jobs@acme.test", subject: "Application: Backend", body: "Dear team,\nI am keen.\n\nSon" };

function api(over: Partial<ChatApi> = {}): ChatApi {
  return {
    createChat: vi.fn(async () => ID),
    upload: vi.fn(async () => {}),
    stream: vi.fn(async () => []),
    lastTurn: vi.fn(async () => ({ running: false, events: [] })),
    report: vi.fn(async () => ""),
    approval: vi.fn(async () => ({ status: "pending" as const, expires_at: inSeconds(900), draft })),
    confirm: vi.fn(async () => ({ text: "Your application was sent. Good luck!", send: null })),
    ...over,
  };
}

const asked = {
  sessionId: ID,
  waiting: false,
  messages: [
    {
      role: "assistant" as const,
      text: "I wrote your application.",
      approval: { job: "Backend Engineer at Acme", callId: "adk-1", approvalId: "call-7" },
    },
  ],
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
  vi.setSystemTime(NOW);
  publish({ busy: false, activeId: null });
});
afterEach(() => vi.useRealTimers());

const approve = () => screen.getByRole("button", { name: "Approve and send" });
const reject = () => screen.getByRole("button", { name: "Reject" });
const ready = () => screen.findByText(/Waiting for your approval to apply to/);

describe("the approval card", () => {
  it("shows what would be sent, as plain text", async () => {
    const fake = api({
      approval: vi.fn(async () => ({
        status: "pending" as const,
        expires_at: inSeconds(900),
        draft: { to: "jobs@acme.test", subject: "<b>Hi</b>", body: "<script>alert(1)</script> **not bold**" },
      })),
    });
    const { container } = render(<ChatView init={asked} api={fake} />);
    await ready();
    expect(fake.approval).toHaveBeenCalledWith("call-7");
    expect(screen.getByText("Backend Engineer at Acme")).toBeInTheDocument();
    expect(screen.getByText("jobs@acme.test")).toBeInTheDocument();
    expect(screen.getByText("<b>Hi</b>")).toBeInTheDocument();
    expect(screen.getByText("<script>alert(1)</script> **not bold**")).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("strong")).toBeNull();
  });

  it("counts down to the expiry", async () => {
    render(<ChatView init={asked} api={api()} />);
    await ready();
    expect(screen.getByText("Expires in 15:00")).toBeInTheDocument();
    await act(async () => void vi.advanceTimersByTime(61_000));
    expect(screen.getByText("Expires in 13:59")).toBeInTheDocument();
  });

  it("after the expiry Approve is off and Reject still works", async () => {
    const fake = api({ approval: vi.fn(async () => ({ status: "pending" as const, expires_at: inSeconds(2), draft })) });
    render(<ChatView init={asked} api={fake} />);
    await ready();
    expect(approve()).not.toBeDisabled();
    await act(async () => void vi.advanceTimersByTime(3000));
    expect(screen.getByText(/expired/)).toBeInTheDocument();
    expect(approve()).toBeDisabled();
    expect(reject()).not.toBeDisabled();
    fireEvent.click(reject());
    await waitFor(() => expect(fake.confirm).toHaveBeenCalledWith(ID, "adk-1", false));
  });

  it("an approval the backend already expired cannot be approved", async () => {
    const fake = api({ approval: vi.fn(async () => ({ status: "expired" as const, expires_at: inSeconds(-5), draft })) });
    render(<ChatView init={asked} api={fake} />);
    await ready();
    expect(approve()).toBeDisabled();
  });

  it("an approval that was already decided offers no buttons to press", async () => {
    const fake = api({ approval: vi.fn(async () => ({ status: "used" as const, expires_at: inSeconds(100), draft })) });
    render(<ChatView init={asked} api={fake} />);
    await ready();
    expect(screen.getByText("already answered")).toBeInTheDocument();
    expect(approve()).toBeDisabled();
    expect(reject()).toBeDisabled();
  });

  it("approving sends one answer to this chat, locks both buttons, and the reply replaces the card", async () => {
    const fake = api();
    render(<ChatView init={asked} api={fake} />);
    await ready();
    fireEvent.click(approve());
    fireEvent.click(approve()); // a double click in the same instant
    fireEvent.click(reject());
    expect(approve()).toBeDisabled();
    expect(reject()).toBeDisabled();
    expect(await screen.findByText("Your application was sent. Good luck!")).toBeInTheDocument();
    expect(fake.confirm).toHaveBeenCalledTimes(1);
    expect(fake.confirm).toHaveBeenCalledWith(ID, "adk-1", true);
    expect(screen.queryByRole("button", { name: "Approve and send" })).toBeNull();
    expect(screen.getByLabelText("Message the advisor")).not.toBeDisabled();
  });

  it("locks the message box and the sidebar while the answer is being sent", async () => {
    let finish: (text: string) => void = () => {};
    const fake = api({ confirm: vi.fn(() => new Promise<{ text: string; send: null }>((resolve) => (finish = (text: string) => resolve({ text, send: null })))) });
    render(<ChatView init={asked} api={fake} />);
    await ready();
    fireEvent.click(reject());
    await waitFor(() => expect(screen.getByLabelText("Message the advisor")).toBeDisabled());
    await act(async () => finish("Rejected. Nothing was sent."));
    // the page says so from the answer itself, in its own words, not only with the advisor's text
    expect(await screen.findByText("Draft rejected")).toBeInTheDocument();
    expect(screen.getByText("Nothing was sent.")).toBeInTheDocument();
  });

  it("says the email was sent, to whom, from the send's own result", async () => {
    const fake = api({
      confirm: vi.fn(async () => ({
        text: "I have prepared your draft, approve it below.",
        send: { status: "sent" as const, to: "jobs@acme.test" },
      })),
    });
    render(<ChatView init={asked} api={fake} />);
    await ready();
    fireEvent.click(approve());
    expect(await screen.findByText("Email sent to jobs@acme.test")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View in Logs" })).toBeInTheDocument();
    // the advisor's words can be stale; the banner replaces them
    expect(screen.queryByText(/approve it below/)).toBeNull();
  });

  it("says why the email was not sent", async () => {
    const fake = api({
      confirm: vi.fn(async () => ({
        text: "",
        send: { status: "failed" as const, why: "The mail server did not accept the message." },
      })),
    });
    render(<ChatView init={asked} api={fake} />);
    await ready();
    fireEvent.click(approve());
    expect(await screen.findByText("Email not sent")).toBeInTheDocument();
    expect(screen.getByText(/The mail server did not accept/)).toBeInTheDocument();
  });

  it("a 409 keeps the card locked, says so in our words, and never asks again", async () => {
    const fake = api({
      confirm: vi.fn(async () => {
        throw new ApiProblem("This chat is still answering, or the approval was already answered.", 409);
      }),
    });
    render(<ChatView init={asked} api={fake} />);
    await ready();
    fireEvent.click(approve());
    expect(await screen.findByRole("alert")).toHaveTextContent(/already answered/);
    expect(screen.getByRole("alert")).toHaveTextContent(/Reload this chat/);
    expect(approve()).toBeDisabled();
    expect(reject()).toBeDisabled();
    fireEvent.click(approve());
    expect(fake.confirm).toHaveBeenCalledTimes(1);
  });

  it("an unreachable server also leaves the card locked", async () => {
    const fake = api({
      confirm: vi.fn(async () => {
        throw new TypeError("fetch failed: secret detail");
      }),
    });
    render(<ChatView init={asked} api={fake} />);
    await ready();
    fireEvent.click(reject());
    expect(await screen.findByRole("alert")).toHaveTextContent("The server could not be reached.");
    expect(screen.queryByText(/secret detail/)).toBeNull();
    expect(reject()).toBeDisabled();
  });

  it("without a draft it shows the advisor's words and no buttons", async () => {
    const fake = api({ approval: vi.fn(async () => ({ status: "pending" as const, expires_at: inSeconds(900), draft: null })) });
    render(<ChatView init={asked} api={fake} />);
    expect(await screen.findAllByText("I wrote your application.")).not.toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Approve and send" })).toBeNull();
  });

  it("when the approval cannot be found, it still shows the words (or says no draft was produced)", async () => {
    const fake = api({
      approval: vi.fn(async () => {
        throw new ApiProblem("Not found.", 404);
      }),
    });
    const init = { ...asked, messages: [{ ...asked.messages[0]!, text: "" }] };
    render(<ChatView init={init} api={fake} />);
    expect(await screen.findByText("No draft was produced.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
  });

  it("an approval request without ids cannot be answered from here", () => {
    const init = { ...asked, messages: [{ ...asked.messages[0]!, approval: { job: "x", callId: null, approvalId: null } }] };
    render(<ChatView init={init} api={api()} />);
    expect(screen.getByText(/cannot be answered from here/)).toBeInTheDocument();
  });
});

describe("the card on its own", () => {
  it("sends one answer however often it is clicked, even if its parent never locks it", async () => {
    const onAnswer = vi.fn();
    render(
      <ApprovalCard
        approval={{ job: "Acme", callId: "c1", approvalId: "ap1" }}
        text=""
        busy={false}
        onAnswer={onAnswer}
        api={api()}
      />,
    );
    await ready();
    fireEvent.click(approve());
    fireEvent.click(approve());
    fireEvent.click(reject());
    expect(onAnswer).toHaveBeenCalledTimes(1);
    expect(onAnswer).toHaveBeenCalledWith(true);
  });
});

describe("the clock", () => {
  it("shows minutes and seconds and never goes below zero", () => {
    expect(clock(900)).toBe("15:00");
    expect(clock(61)).toBe("1:01");
    expect(clock(-3)).toBe("0:00");
  });
});

describe("what the harness refused", () => {
  const denied = (step: string): AdkEvent => ({
    content: { parts: [{ functionResponse: { name: "send_application_email", response: { error: "denied_by_harness", step, code: "x", message: "m" } } }] },
  });
  const calls: AdkEvent = { content: { parts: [{ functionCall: { name: "send_application_email", id: "c", args: {} } }] } };

  const run = async (event: AdkEvent) => {
    const fake = api({
      stream: vi.fn(async (_i, _m, onEvent) => {
        const events = [calls, event, { author: "advisor", content: { parts: [{ text: "I could not send it." }] } }];
        events.forEach(onEvent);
        return events;
      }),
    });
    render(<ChatView init={{ sessionId: ID, messages: [], waiting: false }} api={fake} />);
    fireEvent.change(screen.getByLabelText("Message the advisor"), { target: { value: "send" } });
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("I could not send it.");
  };

  it("is marked with the step that refused it, and the reply links to its logs", async () => {
    await run(denied("scopes"));
    fireEvent.click(screen.getByText(/Worked for/));
    expect(screen.getByText("Refused at scopes")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View in Logs" })).toHaveAttribute("href", `/logs?session=${ID}`);
  });

  it("names only a step it knows: anything else is the harness", async () => {
    await run(denied("<img src=x onerror=alert(1)>"));
    fireEvent.click(screen.getByText(/Worked for/));
    expect(screen.getByText("Refused by the harness")).toBeInTheDocument();
    expect(document.querySelector("img")).toBeNull();
  });
});
