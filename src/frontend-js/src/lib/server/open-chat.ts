import "server-only";

import type { ChatInit } from "@/components/chat/chat-view";
import { buildReply } from "@/lib/chat/reply";
import { chatMessagesOf } from "@/lib/chat/history";
import { type AdkEvent, advisorReply } from "@/lib/events";

import { chatLog, lastTurn } from "./api";

/**
 * An earlier chat, to show again: what was said (words, plus the report id and ranking rows of a scoring
 * answer, so its report card is drawn again; other tool output is not kept in this view), a turn still
 * running (picked up by the page), or the card of a paused approval request.
 */
export async function openChat(sessionId: string): Promise<ChatInit> {
  const [log, last] = await Promise.all([chatLog(sessionId), lastTurn(sessionId)]);
  const messages = chatMessagesOf(log.timeline.flatMap((item) => (item.kind === "message" ? [item] : [])));
  const events = last.events as AdkEvent[];
  if (!last.running && advisorReply(events).confirmation) messages.push({ role: "assistant", ...buildReply(events) });
  return { sessionId, messages, waiting: last.running };
}
