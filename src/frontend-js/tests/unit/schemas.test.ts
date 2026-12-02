import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import {
  ApprovalList,
  ChatList,
  ChatLog,
  NoteList,
  STEP_STATUSES,
  ToolCallList,
  type ToolCallItem,
} from "@/lib/schemas";

/**
 * Contract: tests/fixtures/api/*.json are answers of the real backend, written by
 * tests/test_api_fixtures.py. Each schema must accept the answers it is meant for.
 */

type Fixture = { name: string; request: string; status: number; body: unknown };

const dir = new URL("../../../../tests/fixtures/api/", import.meta.url);
const fixtures = new Map(
  readdirSync(dir)
    .filter((name) => name.endsWith(".json"))
    .map((name) => {
      const fixture = JSON.parse(readFileSync(new URL(name, dir), "utf-8")) as Fixture;
      return [fixture.name, fixture] as const;
    }),
);
const body = (name: string): unknown => {
  const fixture = fixtures.get(name);
  if (!fixture) throw new Error(`no fixture ${name}`);
  return fixture.body;
};

describe("the captured answers", () => {
  it("are there", () => {
    expect(fixtures.size).toBeGreaterThanOrEqual(10);
  });

  it("the chat list parses", () => {
    const chats = ChatList.parse(body("logs_chats"));
    expect(chats.length).toBe(2);
    expect(chats.every((chat) => chat.title.length > 0)).toBe(true);
  });

  it("a chat timeline parses, and holds every kind of item", () => {
    const log = ChatLog.parse(body("logs_chat_timeline"));
    expect(new Set(log.timeline.map((item) => item.kind))).toEqual(new Set(["message", "tool_call", "approval"]));
    const calls = log.timeline.filter((item): item is ToolCallItem => item.kind === "tool_call");
    // every step status the page draws is present in the real data
    expect(new Set(calls.flatMap((call) => call.steps.map((step) => step.status)))).toEqual(new Set(STEP_STATUSES));
    expect(calls.map((call) => call.tool)).toContain("(unknown tool)");
  });

  it("an approval keeps what the page shows and drops the hash and the user", () => {
    const [first] = ApprovalList.parse(body("approvals"));
    expect(first?.payload).toMatchObject({ to: expect.any(String), subject: expect.any(String) });
    expect(first).not.toHaveProperty("payload_hash");
    expect(first).not.toHaveProperty("user_id");
  });

  it("recent tool calls parse and are newest first", () => {
    const calls = ToolCallList.parse(body("logs_tool_calls"));
    expect(calls.length).toBeGreaterThan(3);
    const times = calls.map((call) => Date.parse(call.ts));
    expect(times).toEqual([...times].sort((a, b) => b - a));
  });

  it("the memory list parses, newest first", () => {
    const notes = NoteList.parse(body("memory_list"));
    expect(notes.map((note) => note.kind)).toEqual(["preference", "background"]);
  });

  it("error answers carry the statuses the page maps to a message", () => {
    expect(fixtures.get("memory_unavailable")?.status).toBe(503);
    expect(fixtures.get("memory_no_such_note")?.status).toBe(404);
    expect(fixtures.get("logs_chat_not_found")?.status).toBe(404);
    expect(fixtures.get("unauthorized")?.status).toBe(401);
  });
});

describe("the schemas refuse what is not the contract", () => {
  const log = () => structuredClone(body("logs_chat_timeline")) as { timeline: Record<string, unknown>[] };

  it("an unknown kind of item", () => {
    const broken = log();
    broken.timeline.push({ kind: "weather", ts: "2026-01-01T00:00:00+00:00" });
    expect(ChatLog.safeParse(broken).success).toBe(false);
  });

  it("a step status the page cannot draw", () => {
    const broken = log();
    const call = broken.timeline.find((item) => item.kind === "tool_call") as { steps: { status: string }[] };
    call.steps[0]!.status = "exploded";
    expect(ChatLog.safeParse(broken).success).toBe(false);
  });

  it("a time that is not a time", () => {
    const broken = log();
    broken.timeline[0]!.ts = "yesterday-ish";
    expect(ChatLog.safeParse(broken).success).toBe(false);
  });

  it("a note without text", () => {
    expect(NoteList.safeParse([{ id: "x", kind: "background", created_at: 1 }]).success).toBe(false);
  });
});
