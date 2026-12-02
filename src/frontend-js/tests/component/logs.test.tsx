// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace, refresh: vi.fn() }) }));

import { StepBadges } from "@/components/harness/step-badges";
import { LocalTime } from "@/components/local-time";
import { ApprovalCard, MessageRow, TimelineRow, ToolCallCard } from "@/components/logs/items";
import { LogFilters } from "@/components/logs/log-filters";
import { ALL } from "@/lib/logs";
import type { ApprovalItem, MessageItem, Step, StepStatus, ToolCallItem } from "@/lib/schemas";

const LABELS = ["Arguments", "Who is calling", "Permission", "Rate limit", "Audit log", "Run the tool"];
const KEYS = ["validate", "auth", "scopes", "rate_limit", "audit", "execute"];

const steps = (statuses: StepStatus[], details: string[] = []): Step[] =>
  KEYS.map((step, i) => ({ step, label: LABELS[i]!, status: statuses[i] ?? "passed", detail: details[i] ?? "" }));

const call = (over: Partial<ToolCallItem> = {}): ToolCallItem => ({
  kind: "tool_call",
  ts: "2026-01-01T10:00:30+00:00",
  session_id: "0123456789abcdef0123456789abcdef",
  agent: "analyst",
  tool: "echo",
  args: { text: "hi" },
  decision: "allow",
  code: null,
  result: "ok",
  latency_ms: 3,
  steps: steps([]),
  ...over,
});

beforeEach(() => replace.mockReset());

describe("StepBadges", () => {
  it("draws the six steps in order, numbered, each with its outcome in words", () => {
    render(
      <StepBadges
        steps={steps(["passed", "passed", "denied", "not_reached", "passed", "not_reached"], ["", "", "no permission"])}
      />,
    );
    const list = screen.getByRole("list", { name: "The six harness steps" });
    const items = within(list).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual([
      "1. Arguments: passed",
      "2. Who is calling: passed",
      "3. Permission: refused",
      "4. Rate limit: not reached",
      "5. Audit log: passed",
      "6. Run the tool: not reached",
    ]);
  });

  it("has a word for every status the backend can send", () => {
    render(<StepBadges steps={steps(["passed", "denied", "pending_approval", "not_reached", "error"])} />);
    for (const word of ["passed", "refused", "waiting for approval", "not reached", "failed"]) {
      expect(screen.getAllByText(new RegExp(`: ${word}$`)).length).toBeGreaterThan(0);
    }
  });

  it("shows the detail of a step that ran, and none for a step that was not reached", () => {
    render(
      <StepBadges
        steps={steps(["denied", "not_reached"], ["the arguments did not match the tool's schema", "never shown"])}
      />,
    );
    expect(screen.getByText(/did not match the tool's schema/)).toBeInTheDocument();
    expect(screen.queryByText(/never shown/)).not.toBeInTheDocument();
  });
});

describe("what we did not write is shown as text, never as markup", () => {
  const hostile = '<img src=x onerror="alert(1)"> [click](https://evil.test) **bold**';

  it("a chat message", () => {
    const item: MessageItem = { kind: "message", ts: "2026-01-01T10:00:00+00:00", role: "user", text: hostile };
    const { container } = render(<MessageRow item={item} />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(container.querySelector("strong")).toBeNull();
    expect(screen.getByText(hostile)).toBeInTheDocument();
  });

  it("a tool name, its arguments and a step's detail", () => {
    const item = call({
      tool: '<script>alert("x")</script>',
      args: { note: hostile },
      steps: steps(["denied"], [hostile]),
      decision: "deny",
    });
    const { container } = render(<ToolCallCard item={item} withChat={false} />);
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector('a[href^="https://evil"]')).toBeNull();
  });

  it("an approval's recipient and subject", () => {
    const item: ApprovalItem = {
      kind: "approval",
      ts: "2026-01-01T10:00:00+00:00",
      id: "a1",
      tool: "send_application_email",
      status: "pending",
      payload: { to: "jobs@acme.test", subject: hostile },
      trace_id: null,
      created_at: "2026-01-01T10:00:00+00:00",
      expires_at: "2026-01-01T10:15:00+00:00",
      decided_at: null,
    };
    const { container } = render(<ApprovalCard item={item} withChat />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(screen.getByText(/To jobs@acme.test:/)).toBeInTheDocument();
    expect(screen.getByText("no chat recorded")).toBeInTheDocument();
  });
});

describe("ToolCallCard", () => {
  it("names who called what and the outcome", () => {
    render(<ToolCallCard item={call({ decision: "deny", code: "missing_scope", result: null, steps: steps(["passed", "passed", "denied"]) })} withChat={false} />);
    expect(screen.getByRole("heading", { level: 3 })).toHaveTextContent("analyst → echo");
    expect(screen.getByText("refused at permission")).toBeInTheDocument();
  });

  it("links to its chat only in the all-chats view, and only by its own id", () => {
    const { rerender } = render(<ToolCallCard item={call()} withChat={false} />);
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    rerender(<ToolCallCard item={call()} withChat />);
    expect(screen.getByRole("link")).toHaveAttribute("href", "/logs?session=0123456789abcdef0123456789abcdef");
  });

  it("cuts a long argument line, and shows none when there are no arguments", () => {
    const { rerender } = render(<ToolCallCard item={call({ args: { text: "x".repeat(900) } })} withChat={false} />);
    expect(screen.getByText(/^\{"text":"x+/).textContent!.length).toBeLessThanOrEqual(200);
    rerender(<ToolCallCard item={call({ args: {} })} withChat={false} />);
    expect(screen.queryByText(/Arguments:/)).not.toBeInTheDocument();
  });
});

describe("TimelineRow", () => {
  it("picks the right card for each kind", () => {
    const message: MessageItem = { kind: "message", ts: "2026-01-01T10:00:00+00:00", role: "assistant", text: "done" };
    const { rerender } = render(<TimelineRow item={message} withChat={false} />);
    expect(screen.getByText("Advisor")).toBeInTheDocument();
    rerender(<TimelineRow item={call()} withChat={false} />);
    expect(screen.getByRole("heading", { level: 3 })).toBeInTheDocument();
  });
});

describe("LocalTime", () => {
  it("is UTC, and says so, when rendered on the server", () => {
    expect(renderToString(<LocalTime value="2026-01-01T10:00:30+00:00" />)).toContain("10:00:30 UTC");
  });

  it("switches to the viewer's own time in the browser, with the UTC time as its tooltip", () => {
    render(<LocalTime value="2026-01-01T10:00:30+00:00" />);
    const time = screen.getByText(/\d\d:\d\d:\d\d/);
    expect(time.tagName).toBe("TIME");
    expect(time).toHaveAttribute("datetime", "2026-01-01T10:00:30.000Z");
    expect(time).toHaveAttribute("title", "Thu, 01 Jan 2026 10:00:30 GMT");
  });

  it("does not break on a time it cannot read", () => {
    render(<LocalTime value="garbage" />);
    expect(screen.getByText("unknown time")).toBeInTheDocument();
  });
});

describe("LogFilters", () => {
  const chats = [
    { id: "a".repeat(32), created: "2026-01-01T10:00:00+00:00", title: "first chat" },
    { id: "b".repeat(32), created: "2026-01-02T10:00:00+00:00", title: "second chat" },
  ];
  const params = { session: ALL, from: undefined, problems: false, approvals: false };
  const show = (over = {}) =>
    render(<LogFilters chats={chats} minutes={["2026-01-02T10:00:00.000Z"]} params={{ ...params, ...over }} user="alice" />);

  it("shows the fixed user as read-only, with why", () => {
    show();
    const user = screen.getByLabelText("User");
    expect(user).toHaveValue("alice");
    expect(user).toBeDisabled();
    expect(screen.getByText("You only see your own records.")).toBeInTheDocument();
  });

  it("offers every chat, and picking one changes the address", () => {
    show();
    const select = screen.getByLabelText("Session");
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "All chats",
      expect.stringContaining("first chat"),
      expect.stringContaining("second chat"),
    ]);
    fireEvent.change(select, { target: { value: "b".repeat(32) } });
    expect(replace).toHaveBeenCalledWith(`/logs?session=${"b".repeat(32)}`, { scroll: false });
  });

  it("keeps the other filters when one changes", () => {
    show({ problems: true });
    fireEvent.change(screen.getByLabelText("Created from"), { target: { value: "2026-01-02T10:00:00.000Z" } });
    expect(replace).toHaveBeenCalledWith("/logs?from=2026-01-02T10%3A00%3A00.000Z&problems=1", { scroll: false });
  });

  it("the toggles turn the problems and approvals filters on and off", () => {
    show({ approvals: true });
    const problems = screen.getByLabelText(/Only refused, paused or failed calls/);
    const approvals = screen.getByLabelText("Only sessions with an approval");
    expect(problems).not.toBeChecked();
    expect(approvals).toBeChecked();
    fireEvent.click(problems);
    expect(replace).toHaveBeenLastCalledWith("/logs?problems=1&approvals=1", { scroll: false });
    fireEvent.click(approvals);
    expect(replace).toHaveBeenLastCalledWith("/logs", { scroll: false });
  });

  it("going back to 'Any time' and 'All chats' clears those filters from the address", () => {
    show({ session: "a".repeat(32), from: "2026-01-02T10:00:00.000Z" });
    fireEvent.change(screen.getByLabelText("Created from"), { target: { value: "" } });
    expect(replace).toHaveBeenLastCalledWith(`/logs?session=${"a".repeat(32)}`, { scroll: false });
    fireEvent.change(screen.getByLabelText("Session"), { target: { value: ALL } });
    expect(replace).toHaveBeenLastCalledWith("/logs?from=2026-01-02T10%3A00%3A00.000Z", { scroll: false });
  });

  it("is a plain GET form to /logs, so it still works without script", () => {
    const { container } = show();
    const form = container.querySelector("form")!;
    expect(form).toHaveAttribute("method", "get");
    expect(form).toHaveAttribute("action", "/logs");
    expect(["session", "from", "problems", "approvals"].every((name) => form.querySelector(`[name="${name}"]`))).toBe(true);
  });
});
