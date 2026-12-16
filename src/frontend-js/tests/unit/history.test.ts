import { describe, expect, it } from "vitest";

import { chatMessagesOf } from "@/lib/chat/history";
import type { MessageItem } from "@/lib/schemas";

const at = "2026-12-16T10:00:00+00:00";
const user = (text: string): MessageItem => ({ kind: "message", ts: at, role: "user", text });
const said = (author: string, text: string, more: Partial<MessageItem> = {}): MessageItem => ({
  kind: "message",
  ts: at,
  role: "assistant",
  text,
  author,
  ...more,
});

describe("the reopened chat has one voice: the advisor's", () => {
  it("leaves out a helper agent's words and moves its send banner to the advisor's answer", () => {
    const messages = chatMessagesOf([
      user("rank and send to the best"),
      said("job_application", "The email has been successfully sent.", { send: { sent: true, to: "jobs@acme.test" } }),
      said("advisor", "Your application email has been sent."),
    ]);
    expect(messages.map((m) => m.text)).toEqual(["rank and send to the best", "Your application email has been sent."]);
    expect(messages[1]?.outcome).toEqual({ status: "sent", to: "jobs@acme.test" });
  });

  it("keeps the report card on the advisor's answer", () => {
    const id = "a".repeat(32);
    const messages = chatMessagesOf([
      user("rank"),
      said("advisor", "Top match is X.", { report_id: id, ranking: [{ job: "x", overall: 80, bucket: "strong" }] }),
    ]);
    expect(messages[1]?.reportId).toBe(id);
    expect(messages[1]?.ranking).toHaveLength(1);
  });

  it("keeps a helper's words when the advisor never answered after them", () => {
    const messages = chatMessagesOf([user("apply"), said("job_application", "Sent.", { send: { sent: true, to: null } })]);
    expect(messages.map((m) => m.text)).toEqual(["apply", "Sent."]);
    expect(messages[1]?.outcome).toEqual({ status: "sent", to: null });
  });

  it("does not leak a helper's banner into the next question", () => {
    const messages = chatMessagesOf([
      user("apply"),
      said("job_application", "Sent.", { send: { sent: true, to: "a@b.test" } }),
      user("thanks"),
      said("advisor", "You are welcome."),
    ]);
    expect(messages.map((m) => m.text)).toEqual(["apply", "Sent.", "thanks", "You are welcome."]);
    expect(messages[3]?.outcome).toBeUndefined();
  });

  it("treats a message with no author (an older log) as the advisor's", () => {
    const old: MessageItem = { kind: "message", ts: at, role: "assistant", text: "Hello." };
    expect(chatMessagesOf([user("hi"), old]).map((m) => m.text)).toEqual(["hi", "Hello."]);
  });
});
