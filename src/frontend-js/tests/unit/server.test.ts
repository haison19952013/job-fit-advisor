import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/server/backend", () => ({ backendFetch: vi.fn() }));

import { DELETE } from "@/app/api/memory/[id]/route";
import { BackendError, chatLog, listApprovals, listChats, listNotes, recentToolCalls } from "@/lib/server/api";
import { backendFetch } from "@/lib/server/backend";
import { ConfigError } from "@/lib/server/config";
import { publicStatus } from "@/lib/server/guard";

const fetchMock = vi.mocked(backendFetch);

const fixtureDir = new URL("../../../../tests/fixtures/api/", import.meta.url);
const fixture = (name: string) => JSON.parse(readFileSync(new URL(`${name}.json`, fixtureDir), "utf-8")).body as unknown;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

beforeEach(() => fetchMock.mockReset());

describe("the read functions", () => {
  it("parse the real answers", async () => {
    fetchMock.mockResolvedValueOnce(json(fixture("memory_list")));
    expect((await listNotes()).map((n) => n.kind)).toEqual(["preference", "background"]);
    fetchMock.mockResolvedValueOnce(json(fixture("logs_chats")));
    expect(await listChats()).toHaveLength(2);
    fetchMock.mockResolvedValueOnce(json(fixture("approvals")));
    expect(await listApprovals()).toHaveLength(2);
  });

  it("call the backend's fixed paths", async () => {
    fetchMock.mockImplementation(async () => json([])); // a fresh Response each time (a body is read once)
    await listChats();
    await listNotes();
    await listApprovals();
    await recentToolCalls(200);
    expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([
      "/logs/chats",
      "/memory",
      "/approvals",
      "/logs/tool-calls?limit=200",
    ]);
  });

  it("keep the tool-call limit inside what the backend allows", async () => {
    fetchMock.mockImplementation(async () => json([])); // a fresh Response each time (a body is read once)
    await recentToolCalls(100000);
    await recentToolCalls(-5);
    expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([
      "/logs/tool-calls?limit=500",
      "/logs/tool-calls?limit=1",
    ]);
  });

  it("refuse a chat id that is not one without asking the backend", async () => {
    for (const bad of ["../approvals", "abc", "0".repeat(31), `${"0".repeat(32)}/x`]) {
      await expect(chatLog(bad)).rejects.toMatchObject({ status: 404 });
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("turn a backend error into a BackendError with its status", async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: "long-term memory is not available" }, 503));
    await expect(listNotes()).rejects.toMatchObject({ name: "BackendError", status: 503 });
  });

  it("turn an answer that is not the contract into a 502, not a broken page", async () => {
    fetchMock.mockResolvedValueOnce(json([{ id: "x" }]));
    await expect(listNotes()).rejects.toMatchObject({ status: 502 });
    fetchMock.mockResolvedValueOnce(new Response("<html>oops</html>", { status: 200 }));
    await expect(listNotes()).rejects.toMatchObject({ status: 502 });
  });
});

describe("DELETE /api/memory/[id]", () => {
  const ID = "123e4567-e89b-12d3-a456-426614174000";
  const own = {
    host: "127.0.0.1:8502",
    origin: "http://127.0.0.1:8502",
    "x-requested-with": "job-fit-web",
  };
  const call = (id = ID, headers: Record<string, string> = own) =>
    DELETE(new Request(`http://127.0.0.1:8502/api/memory/${id}`, { method: "DELETE", headers }), {
      params: Promise.resolve({ id }),
    });

  it("deletes the note and says which", async () => {
    fetchMock.mockResolvedValueOnce(json({ deleted: ID }));
    const response = await call();
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ deleted: ID });
    expect(fetchMock).toHaveBeenCalledWith(`/memory/${ID}`, { method: "DELETE" });
  });

  it("refuses a call from another site before anything reaches the backend", async () => {
    const response = await call(ID, { ...own, origin: "https://evil.example" });
    expect(response.status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("refuses a call without the app's own header", async () => {
    const without = Object.fromEntries(Object.entries(own).filter(([name]) => name !== "x-requested-with"));
    expect((await call(ID, without)).status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("refuses an id that is not a note id, so no other path can be built from it", async () => {
    for (const bad of ["abc", "../logs/chats", "123e4567-e89b-12d3-a456-426614174000/../x"]) {
      expect((await call(bad)).status).toBe(404);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("passes on our own statuses with fixed sentences", async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: "no such note" }, 404));
    expect((await call()).status).toBe(404);
    fetchMock.mockResolvedValueOnce(json({ detail: "long-term memory is not available" }, 503));
    const unavailable = await call();
    expect(unavailable.status).toBe(503);
    expect(await unavailable.json()).toEqual({ error: "That service is not running." });
  });

  it("never passes a backend failure's text to the browser", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    fetchMock.mockResolvedValueOnce(json({ detail: "Traceback: secret path C:\\x\\y.py" }, 500));
    const response = await call();
    expect(response.status).toBe(502);
    expect(JSON.stringify(await response.json())).not.toMatch(/Traceback|secret|C:/);
  });

  it("answers 502 when the backend cannot be reached, and 500 (generic) when this server is not set up", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    fetchMock.mockRejectedValueOnce(new TypeError("fetch failed: ECONNREFUSED 127.0.0.1:8000"));
    const down = await call();
    expect(down.status).toBe(502);
    expect(JSON.stringify(await down.json())).not.toContain("ECONNREFUSED");
    fetchMock.mockRejectedValueOnce(new ConfigError("USER_API_KEY is not set"));
    const unset = await call();
    expect(unset.status).toBe(500);
    expect(JSON.stringify(await unset.json())).not.toContain("USER_API_KEY");
  });
});

describe("publicStatus", () => {
  it("keeps ours and turns everything else into 502", () => {
    expect([401, 404, 409, 413, 415, 422, 503].map(publicStatus)).toEqual([401, 404, 409, 413, 415, 422, 503]);
    expect([400, 500, 504, 418].map(publicStatus)).toEqual([502, 502, 502, 502]);
  });
});

describe("BackendError", () => {
  it("carries the status and a message that names no secret", () => {
    const error = new BackendError(503);
    expect(error.status).toBe(503);
    expect(error.message).toBe("the backend answered 503");
  });
});
