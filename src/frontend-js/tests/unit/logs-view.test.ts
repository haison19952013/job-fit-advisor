import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/server/backend", () => ({ backendFetch: vi.fn() }));

import { ALL, type LogParams } from "@/lib/logs";
import { backendFetch } from "@/lib/server/backend";
import { loadLogsView } from "@/lib/server/logs-view";

const fetchMock = vi.mocked(backendFetch);

const A = "a".repeat(32);
const B = "b".repeat(32);
const NONE = "c".repeat(32);

const chat = (id: string, created: string, title: string) => ({
  session_id: id,
  user: "alice",
  agent: "advisor",
  created,
  last_update: created,
  title,
});

const message = (ts: string, text: string) => ({ kind: "message", ts, role: "user", text });
const step = (name: string, label: string, status = "passed") => ({ step: name, label, status, detail: "" });
const steps = (status = "passed") => [
  step("validate", "Arguments", status),
  step("auth", "Who is calling"),
  step("scopes", "Permission"),
  step("rate_limit", "Rate limit"),
  step("audit", "Audit log"),
  step("execute", "Run the tool"),
];
const toolCall = (ts: string, session: string, decision = "allow") => ({
  kind: "tool_call",
  ts,
  session_id: session,
  agent: "advisor",
  tool: "list_my_files",
  args: {},
  decision,
  code: decision === "deny" ? "invalid_arguments" : null,
  result: decision === "deny" ? null : "ok",
  latency_ms: decision === "deny" ? null : 3,
  steps: steps(decision === "deny" ? "denied" : "passed"),
});
const approval = (ts: string, trace: string, status = "pending") => ({
  kind: "approval",
  ts,
  id: `call-${trace}`,
  tool: "send_application_email",
  status,
  payload: { to: "jobs@acme.test", subject: "Hi" },
  trace_id: trace,
  created_at: ts,
  expires_at: ts,
  decided_at: null,
});

const chats = [
  chat(B, "2026-01-02T10:00:00+00:00", "second"),
  chat(A, "2026-01-01T10:00:00+00:00", "first"),
];
const routes: Record<string, unknown> = {
  "/logs/chats": chats,
  "/approvals": [approval("2026-01-02T10:05:00+00:00", B)],
  "/logs/tool-calls?limit=200": [
    toolCall("2026-01-02T10:03:00+00:00", B),
    toolCall("2026-01-01T10:03:00+00:00", A, "deny"),
  ],
  [`/logs/chats/${A}`]: {
    session_id: A,
    user: "alice",
    agent: "advisor",
    timeline: [
      message("2026-01-01T10:00:01+00:00", "hello"),
      toolCall("2026-01-01T10:00:02+00:00", A, "deny"),
      toolCall("2026-01-01T10:00:03+00:00", A),
    ],
    truncated: true,
  },
};

const params = (over: Partial<LogParams> = {}): LogParams => ({
  session: ALL,
  from: undefined,
  problems: false,
  approvals: false,
  ...over,
});

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation(async (path) => {
    if (!(path in routes)) return new Response("{}", { status: 404 });
    return new Response(JSON.stringify(routes[path]), { status: 200 });
  });
});

describe("loadLogsView: all chats", () => {
  it("mixes the latest tool calls and the approvals, newest first, and names the user", async () => {
    const view = await loadLogsView(params());
    expect(view.chat).toBeNull();
    expect(view.items.map((item) => item.kind)).toEqual(["approval", "tool_call", "tool_call"]);
    expect(view.items.map((item) => item.ts)).toEqual([
      "2026-01-02T10:05:00+00:00",
      "2026-01-02T10:03:00+00:00",
      "2026-01-01T10:03:00+00:00",
    ]);
    expect(view.user).toBe("alice");
    expect(view.truncated).toBe(false);
  });

  it("reads the chat list, the approvals and the latest 200 calls, and nothing else", async () => {
    await loadLogsView(params());
    expect(fetchMock.mock.calls.map(([path]) => path).sort()).toEqual(
      ["/approvals", "/logs/chats", "/logs/tool-calls?limit=200"].sort(),
    );
  });

  it("applies the problem filter and the Created filter", async () => {
    const problems = await loadLogsView(params({ problems: true }));
    expect(problems.visible.map((item) => item.kind)).toEqual(["tool_call"]); // the refused one; the pending approval is not a problem
    const late = await loadLogsView(params({ from: "2026-01-02T10:00:00.000Z" }));
    expect(late.visible).toHaveLength(2);
    expect(late.items).toHaveLength(3); // the menu still offers every minute that has records
    expect(late.minutes).toEqual([
      "2026-01-02T10:05:00.000Z",
      "2026-01-02T10:03:00.000Z",
      "2026-01-01T10:03:00.000Z",
    ]);
  });
});

describe("loadLogsView: one chat", () => {
  it("shows its timeline, oldest first as the backend sent it, and says when it was cut", async () => {
    const view = await loadLogsView(params({ session: A }));
    expect(view.chat?.session_id).toBe(A);
    expect(view.items.map((item) => item.kind)).toEqual(["message", "tool_call", "tool_call"]);
    expect(view.truncated).toBe(true);
    expect(fetchMock.mock.calls.map(([path]) => path)).not.toContain("/logs/tool-calls?limit=200");
  });

  it("an id that is not one of the user's chats falls back to all chats, without asking the backend for it", async () => {
    const view = await loadLogsView(params({ session: NONE }));
    expect(view.chat).toBeNull();
    expect(fetchMock.mock.calls.map(([path]) => path)).not.toContain(`/logs/chats/${NONE}`);
  });

  it("an id that is not even an id is just as harmless", async () => {
    const view = await loadLogsView(params({ session: "../approvals" }));
    expect(view.chat).toBeNull();
  });
});

describe("loadLogsView: only sessions with an approval", () => {
  it("offers only the chats an approval was asked in", async () => {
    const view = await loadLogsView(params({ approvals: true }));
    expect(view.offered.map((c) => c.session_id)).toEqual([B]);
  });

  it("a chat without an approval is no longer on offer, so the view falls back to all chats", async () => {
    const view = await loadLogsView(params({ approvals: true, session: A }));
    expect(view.chat).toBeNull();
  });

  it("a chat with an approval stays selectable", async () => {
    routes[`/logs/chats/${B}`] = { session_id: B, user: "alice", agent: "advisor", timeline: [], truncated: false };
    const view = await loadLogsView(params({ approvals: true, session: B }));
    expect(view.chat?.session_id).toBe(B);
    expect(view.visible).toEqual([]);
  });
});

describe("loadLogsView: a backend that fails", () => {
  it("throws, so the page can say so instead of drawing half of it", async () => {
    fetchMock.mockImplementation(async () => new Response("{}", { status: 503 }));
    await expect(loadLogsView(params())).rejects.toMatchObject({ name: "BackendError", status: 503 });
  });
});
