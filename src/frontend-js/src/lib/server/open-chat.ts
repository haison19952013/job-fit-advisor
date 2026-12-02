import "server-only";

import type { ChatInit } from "@/components/chat/chat-view";
import { buildReply } from "@/lib/chat/reply";
import { type AdkEvent, advisorReply } from "@/lib/events";

import { chatLog, lastTurn } from "./api";

/**
 * An earlier chat, to show again: what was said (words only; reports and tool output are not kept in this
 * view), a turn still running (picked up by the page), or the card of a paused approval request.
 */
export async function openChat(sessionId: string): Promise<ChatInit> {
  const [log, last] = await Promise.all([chatLog(sessionId), lastTurn(sessionId)]);
  const messages: ChatInit["messages"] = log.timeline.flatMap((item) =>
    item.kind === "message" ? [{ role: item.role, text: item.text }] : [],
  );
  const events = last.events as AdkEvent[];
  if (!last.running && advisorReply(events).confirmation) messages.push({ role: "assistant", ...buildReply(events) });
  return { sessionId, messages, waiting: last.running };
}
