import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/server/backend", () => ({
  backendFetch: vi.fn(),
  config: () => ({ backendUrl: "http://127.0.0.1:8000", apiKey: "SECRET-KEY", requestTimeoutMs: 300000, maxUploadBytes: 1000 }),
}));

import { GET as approvalRoute } from "@/app/api/approvals/[id]/route";
import { GET as chats } from "@/app/api/chats/route";
import { POST as confirm } from "@/app/api/chat/[id]/confirm/route";
import { POST as createChat } from "@/app/api/chat/route";
import { POST as upload } from "@/app/api/chat/[id]/files/route";
import { GET as lastTurn } from "@/app/api/chat/[id]/last-turn/route";
import { POST as turn } from "@/app/api/chat/[id]/turn/route";
import { GET as report } from "@/app/api/reports/[id]/route";
import { backendFetch } from "@/lib/server/backend";

const fetchMock = vi.mocked(backendFetch);
const ID = "0123456789abcdef0123456789abcdef";
const params = (id: string) => ({ params: Promise.resolve({ id }) });

const own = { host: "127.0.0.1:8502", origin: "http://127.0.0.1:8502", "x-requested-with": "job-fit-web" };
const foreign = { host: "127.0.0.1:8502", origin: "http://evil.example", "x-requested-with": "job-fit-web" };
const noHeader = { host: "127.0.0.1:8502", origin: "http://127.0.0.1:8502" };

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const post = (url: string, headers: Record<string, string>, body?: BodyInit) =>
  new Request(`http://127.0.0.1:8502${url}`, { method: "POST", headers, body });

beforeEach(() => fetchMock.mockReset());

describe("every route that changes something", () => {
  const calls: [string, () => Promise<Response>][] = [
    ["create chat", () => createChat(post("/api/chat", foreign))],
    ["upload", () => upload(post(`/api/chat/${ID}/files?kind=cv`, foreign, new FormData()), params(ID))],
    ["confirm", () => confirm(post(`/api/chat/${ID}/confirm`, foreign, JSON.stringify({ call_id: "c1", confirmed: true })), params(ID))],
    ["turn", () => turn(post(`/api/chat/${ID}/turn`, foreign, JSON.stringify({ message: "hi" })), params(ID))],
  ];
  it.each(calls)("refuses a page from another site: %s", async (_name, run) => {
    const response = await run();
    expect(response.status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("refuses a call without the request header", async () => {
    expect((await createChat(post("/api/chat", noHeader))).status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("POST /api/chat", () => {
  it("starts a chat with the advisor and nothing from the browser in the body", async () => {
    fetchMock.mockResolvedValueOnce(json({ session_id: ID }));
    const response = await createChat(post("/api/chat", own, JSON.stringify({ agent: "analyst", state: { x: 1 } })));
    expect(await response.json()).toEqual({ session_id: ID });
    const [path, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(path).toBe("/ai/sessions");
    expect(JSON.parse(init.body as string)).toEqual({ agent: "advisor", state: {} });
  });

  it("does not pass on an id that is not one", async () => {
    fetchMock.mockResolvedValueOnce(json({ session_id: "../x" }));
    expect((await createChat(post("/api/chat", own))).status).toBe(502);
  });
});

describe("POST /api/chat/[id]/turn", () => {
  it("sends the message to the advisor and streams the answer through", async () => {
    fetchMock.mockResolvedValueOnce(new Response('data: {"a":1}\n\n', { headers: { "content-type": "text/event-stream" } }));
    const response = await turn(post(`/api/chat/${ID}/turn`, own, JSON.stringify({ message: "hi", agent: "analyst" })), params(ID));
    expect(response.headers.get("content-type")).toBe("text/event-stream");
    expect(response.headers.get("cache-control")).toContain("no-transform");
    expect(await response.text()).toBe('data: {"a":1}\n\n');
    const [path, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(path).toBe("/ai/run/stream");
    expect(JSON.parse(init.body as string)).toEqual({ agent: "advisor", session_id: ID, message: "hi" });
  });

  it("refuses an id that is not a chat id, and a message that is empty, not text or too long", async () => {
    expect((await turn(post("/api/chat/..%2Fx/turn", own, "{}"), params("../x"))).status).toBe(404);
    for (const body of [{}, { message: "" }, { message: 5 }, { message: "a".repeat(20001) }]) {
      expect((await turn(post(`/api/chat/${ID}/turn`, own, JSON.stringify(body)), params(ID))).status).toBe(422);
    }
    expect((await turn(post(`/api/chat/${ID}/turn`, own, "not json"), params(ID))).status).toBe(422);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("tells the browser a chat that is still answering is busy, in our own words", async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: "internal: trace id 123" }, 409));
    const response = await turn(post(`/api/chat/${ID}/turn`, own, JSON.stringify({ message: "hi" })), params(ID));
    expect(response.status).toBe(409);
    const text = await response.text();
    expect(text).toContain("still answering");
    expect(text).not.toContain("trace id");
  });

  it("turns a backend crash into a generic 502", async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: "Traceback ..." }, 500));
    const response = await turn(post(`/api/chat/${ID}/turn`, own, JSON.stringify({ message: "hi" })), params(ID));
    expect(response.status).toBe(502);
    expect(await response.text()).not.toContain("Traceback");
  });
});

describe("POST /api/chat/[id]/files", () => {
  const form = (file: File) => {
    const data = new FormData();
    data.set("file", file, file.name);
    return data;
  };

  it("attaches a file to this chat with the kind asked for", async () => {
    fetchMock.mockResolvedValueOnce(json({ file_id: "x", kind: "cv", bytes: 3 }));
    const response = await upload(post(`/api/chat/${ID}/files?kind=cv`, own, form(new File(["abc"], "cv.pdf"))), params(ID));
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ ok: true });
    expect(fetchMock.mock.calls[0]?.[0]).toBe(`/files?kind=cv&chat=${ID}`);
  });

  it("refuses a wrong type, an empty file, a big file and a bad kind before the backend sees them", async () => {
    const run = (file: File, kind = "cv") => upload(post(`/api/chat/${ID}/files?kind=${kind}`, own, form(file)), params(ID));
    expect((await run(new File(["abc"], "cv.exe"))).status).toBe(415);
    expect((await run(new File([], "cv.pdf"))).status).toBe(422);
    expect((await run(new File(["a".repeat(1001)], "cv.pdf"))).status).toBe(413);
    expect((await run(new File(["abc"], "cv.pdf"), "other")).status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("the read routes", () => {
  it("last-turn asks for the advisor's chat only", async () => {
    fetchMock.mockResolvedValueOnce(json({ running: true, events: [] }));
    const response = await lastTurn(new Request("http://127.0.0.1:8502/x"), params(ID));
    expect(await response.json()).toEqual({ running: true, events: [] });
    expect(fetchMock.mock.calls[0]?.[0]).toBe(`/ai/sessions/${ID}?agent=advisor`);
    expect((await lastTurn(new Request("http://127.0.0.1:8502/x"), params("nope"))).status).toBe(404);
  });

  it("report returns text and refuses an id that is not a report id", async () => {
    fetchMock.mockResolvedValueOnce(new Response("# Report"));
    const response = await report(new Request("http://127.0.0.1:8502/x"), params(ID));
    expect(response.headers.get("content-type")).toContain("text/plain");
    expect(await response.text()).toBe("# Report");
    expect((await report(new Request("http://127.0.0.1:8502/x"), params("../logs"))).status).toBe(404);
  });

  it("chats lists the advisor's chats only, at most ten, without the user's id", async () => {
    const many = Array.from({ length: 12 }, (_, i) => ({
      session_id: ID,
      user: "demo-user",
      agent: i === 0 ? "analyst" : "advisor",
      created: "2026-12-01T10:00:00+00:00",
      last_update: "2026-12-01T10:00:00+00:00",
      title: `chat ${i}`,
    }));
    fetchMock.mockResolvedValueOnce(json(many));
    const list = (await (await chats()).json()) as { id: string; title: string }[];
    expect(list).toHaveLength(10);
    expect(list[0]?.title).toBe("chat 1");
    expect(JSON.stringify(list)).not.toContain("demo-user");
  });

  it("never puts the API key in an answer", async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: "bad key SECRET-KEY" }, 401));
    const response = await lastTurn(new Request("http://127.0.0.1:8502/x"), params(ID));
    expect(await response.text()).not.toContain("SECRET-KEY");
  });
});

describe("POST /api/chat/[id]/confirm", () => {
  const send = (body: unknown, id = ID) => confirm(post(`/api/chat/${id}/confirm`, own, JSON.stringify(body)), params(id));
  const events = [{ author: "advisor", content: { parts: [{ text: "Sent. Good luck!" }] } }];

  it("passes the yes or no to the advisor's chat and returns only the last words", async () => {
    fetchMock.mockResolvedValueOnce(json(events));
    const response = await send({ call_id: "adk-1", confirmed: true, agent: "analyst", session_id: "x" });
    expect(await response.json()).toEqual({ text: "Sent. Good luck!", send: null }); // no send in these events
    const [path, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(path).toBe("/ai/confirm");
    expect(JSON.parse(init.body as string)).toEqual({ agent: "advisor", session_id: ID, call_id: "adk-1", confirmed: true });
  });

  it("sends a no as a no", async () => {
    fetchMock.mockResolvedValueOnce(json(events));
    await send({ call_id: "adk-1", confirmed: false });
    expect(JSON.parse((fetchMock.mock.calls[0]?.[1] as RequestInit).body as string).confirmed).toBe(false);
  });

  it("refuses a call id or a chat id that is not one, and an answer that is not true or false", async () => {
    const bad = [
      { confirmed: true },
      { call_id: "bad id!", confirmed: true },
      { call_id: "x".repeat(101), confirmed: true },
      { call_id: "a", confirmed: "yes" },
      { call_id: "a" },
    ];
    for (const body of bad) expect((await send(body)).status).toBe(422);
    expect((await send({ call_id: "a", confirmed: true }, "../x")).status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("says in our words that the approval was already answered, and asks the backend only once", async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: "no approval request with that id in this chat" }, 409));
    const response = await send({ call_id: "adk-1", confirmed: true });
    expect(response.status).toBe(409);
    expect(await response.text()).toContain("already answered");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("turns a backend answer that is not a list of events into a 502", async () => {
    fetchMock.mockResolvedValueOnce(json({ unexpected: true }));
    expect((await send({ call_id: "adk-1", confirmed: true })).status).toBe(502);
  });

  it("reads the captured answer of a real approval", async () => {
    const path = new URL("../../../../tests/fixtures/events/captured_approval_answered.json", import.meta.url);
    const real = JSON.parse(readFileSync(path, "utf-8")) as { events: unknown[]; expected: { last_text: string } };
    fetchMock.mockResolvedValueOnce(json(real.events));
    const response = await send({ call_id: "adk-1", confirmed: true });
    expect(await response.json()).toEqual({ text: real.expected.last_text, send: { status: "sent", to: "jobs@acme.test" } });
  });
});

describe("GET /api/approvals/[id]", () => {
  const row = (id: string, status = "pending") => ({
    kind: "approval",
    ts: "2026-12-01T10:00:00+00:00",
    id,
    user_id: "demo-user",
    tool: "send_application_email",
    payload_hash: "deadbeef",
    payload: { to: "jobs@acme.test", subject: "Hi", body: "Dear team", extra: "kept on the server" },
    status,
    created_at: "2026-12-01T10:00:00+00:00",
    expires_at: "2026-12-01T10:15:00+00:00",
    decided_at: null,
    trace_id: ID,
  });
  const get = (id: string) => approvalRoute(new Request("http://127.0.0.1:8502/x"), params(id));

  it("returns the matching approval cut down to what the card shows", async () => {
    fetchMock.mockResolvedValueOnce(json([row("other"), row("call-7")]));
    const body = await (await get("call-7")).json();
    expect(body).toEqual({
      status: "pending",
      expires_at: "2026-12-01T10:15:00+00:00",
      draft: { to: "jobs@acme.test", subject: "Hi", body: "Dear team" },
    });
    const text = JSON.stringify(body);
    for (const hidden of ["demo-user", "deadbeef", "kept on the server", "other"]) expect(text).not.toContain(hidden);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/approvals");
  });

  it("has no draft when the payload is not one", async () => {
    fetchMock.mockResolvedValueOnce(json([{ ...row("call-7"), payload: { to: 5 } }]));
    expect((await (await get("call-7")).json()).draft).toBeNull();
  });

  it("is a 404 for an approval that is not there or an id that is not one", async () => {
    fetchMock.mockResolvedValueOnce(json([row("call-7")]));
    expect((await get("call-8")).status).toBe(404);
    expect((await get("../x")).status).toBe(404);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
