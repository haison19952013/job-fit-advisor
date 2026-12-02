import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/server/backend", () => ({ backendFetch: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn(), refresh: vi.fn() }) }));

import LogsPage from "@/app/logs/page";
import MemoryPage from "@/app/memory/page";
import { backendFetch } from "@/lib/server/backend";

/**
 * The two pages, rendered on the server as Next.js would, against answers captured from the real
 * backend (tests/fixtures/api/): the fetch, the schema check, the view logic and the components
 * together. No browser: what a page looks like is for a person to judge; this shows what it says.
 */

const fetchMock = vi.mocked(backendFetch);
const dir = new URL("../../../../tests/fixtures/api/", import.meta.url);
const captured = (name: string) => JSON.parse(readFileSync(new URL(`${name}.json`, dir), "utf-8")) as { status: number; body: unknown };

function backendAnswers(answers: Record<string, { status: number; body: unknown }>) {
  fetchMock.mockImplementation(async (path) => {
    const answer = answers[path];
    if (!answer) return new Response("{}", { status: 404 });
    return new Response(JSON.stringify(answer.body), { status: answer.status });
  });
}

const html = async (page: Promise<React.ReactElement>) => renderToStaticMarkup(await page);
const logs = (search: Record<string, string> = {}) => html(LogsPage({ searchParams: Promise.resolve(search) }));

beforeEach(() => {
  fetchMock.mockReset();
  vi.spyOn(console, "error").mockImplementation(() => {});
});

describe("the Memory page", () => {
  it("lists the notes from the real answer, newest first, each with a Delete button", async () => {
    backendAnswers({ "/memory": captured("memory_list") });
    const page = await html(MemoryPage());
    expect(page).toContain("Prefers remote roles in Europe.");
    expect(page).toContain("Writes Rust and Go; five years in backend work.");
    expect(page.indexOf("Prefers remote")).toBeLessThan(page.indexOf("Writes Rust"));
    expect(page.match(/Delete note:/g)).toHaveLength(2);
    expect(page).not.toContain("Nothing saved yet");
  });

  it("says so when there is nothing saved, and points to the chat", async () => {
    backendAnswers({ "/memory": { status: 200, body: [] } });
    const page = await html(MemoryPage());
    expect(page).toContain("Nothing saved yet");
    expect(page).toContain('href="/chat"');
  });

  it("explains a memory that is switched off in its own words (not as an error)", async () => {
    backendAnswers({ "/memory": captured("memory_unavailable") });
    const page = await html(MemoryPage());
    expect(page).toContain("Long-term memory is not running");
    expect(page).toContain("Chatting still works");
    expect(page).not.toContain('role="alert"');
  });

  it("gives a fixed sentence, never the backend's text, when something else is wrong", async () => {
    backendAnswers({ "/memory": { status: 500, body: { detail: "Traceback (most recent call last): C:\\secret\\x.py" } } });
    const page = await html(MemoryPage());
    expect(page).toContain("Your notes could not be loaded");
    expect(page).toContain("The backend failed this request. Please try again.");
    expect(page).not.toMatch(/Traceback|secret/);
    expect(page).toContain('role="alert"');
  });

  it("treats an answer that is not what the page expects as a failure, not half a page", async () => {
    backendAnswers({ "/memory": { status: 200, body: [{ id: "x" }] } });
    expect(await html(MemoryPage())).toContain("Your notes could not be loaded");
  });
});

describe("the Logs page", () => {
  const chats = captured("logs_chats").body as { session_id: string }[];
  const first = chats[0]!.session_id;
  const answers = () => ({
    "/logs/chats": captured("logs_chats"),
    "/approvals": captured("approvals"),
    "/logs/tool-calls?limit=200": captured("logs_tool_calls"),
    [`/logs/chats/${first}`]: captured("logs_chat_timeline"),
  });

  it("all chats: the latest calls with their decisions, the approvals, and the user", async () => {
    backendAnswers(answers());
    const page = await logs();
    expect(page).toContain("All chats, newest first (the latest 200 tool calls).");
    expect(page).toContain("analyst");
    expect(page).toContain("refused at permission");
    expect(page).toContain("waiting for your approval");
    expect(page).toContain("approval");
    expect(page).toMatch(/value="alice"/);
    expect(page).toContain("You only see your own records.");
    expect(page).toContain("chat 00000000"); // a link to the chat each record belongs to, in this view
  });

  it("one chat: its messages and calls in order, with the six steps and no chat link on each card", async () => {
    backendAnswers(answers());
    const page = await logs({ session: first });
    expect(page).toContain(`Chat ${first} with harness_demo, oldest first.`);
    expect(page).toContain("go"); // what the user wrote
    expect(page).toContain("1. Arguments");
    expect(page).toContain("6. Run the tool");
    expect(page).not.toContain("chat 00000000");
    expect(page.indexOf("You")).toBeLessThan(page.indexOf("Advisor"));
  });

  it("a tool name the model made up is shown as the backend replaced it, never as a link", async () => {
    backendAnswers(answers());
    const page = await logs({ session: first });
    expect(page).toContain("(unknown tool)");
    expect(page).not.toContain("evil.test");
  });

  it("only problems: keeps the refusals and the failed tool, drops the healthy call and the messages", async () => {
    backendAnswers(answers());
    const page = await logs({ session: first, problems: "1" });
    expect(page).toContain("refused at permission");
    expect(page).toContain("allowed, but the tool failed");
    expect(page).not.toContain(">You<");
    expect(page.match(/>allowed</g)).toBeNull();
  });

  it("says so when no record matches", async () => {
    backendAnswers(answers());
    const page = await logs({ session: first, from: "2099-01-01T00:00:00.000Z" });
    expect(page).toContain("Nothing matches these filters.");
  });

  it("an unknown chat id shows all chats instead of an error", async () => {
    backendAnswers(answers());
    const page = await logs({ session: "f".repeat(32) });
    expect(page).toContain("All chats, newest first");
  });

  it("a backend that is down gives a fixed sentence and no stack", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed: connect ECONNREFUSED 127.0.0.1:8000"));
    const page = await logs();
    expect(page).toContain("The logs could not be loaded");
    expect(page).toContain("The backend failed this request. Please try again.");
    expect(page).not.toContain("ECONNREFUSED");
  });

  it("a rejected key says what to check", async () => {
    backendAnswers({ "/logs/chats": captured("unauthorized"), "/approvals": captured("unauthorized") });
    expect(await logs()).toContain("The frontend&#x27;s API key was rejected. Check USER_API_KEY.");
  });
});
