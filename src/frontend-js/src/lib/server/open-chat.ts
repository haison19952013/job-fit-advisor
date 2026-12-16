import "server-only";

import type { ChatInit } from "@/components/chat/chat-view";
import { buildReply } from "@/lib/chat/reply";
import { type AdkEvent, advisorReply, type JsonObject, sendOutcomeOf } from "@/lib/events";
import { Ranking } from "@/lib/schemas";

import { chatLog, lastTurn } from "./api";

/**
 * An earlier chat, to show again: what was said (words, plus the report id and ranking rows of a scoring
 * answer, so its report card is drawn again; other tool output is not kept in this view), a turn still
 * running (picked up by the page), or the card of a paused approval request.
 */
export async function openChat(sessionId: string): Promise<ChatInit> {
  const [log, last] = await Promise.all([chatLog(sessionId), lastTurn(sessionId)]);
  const messages: ChatInit["messages"] = log.timeline.flatMap((item) => {
    if (item.kind !== "message") return [];
    const message: ChatInit["messages"][number] = { role: item.role, text: item.text };
    if (item.role === "assistant" && item.report_id) {
      message.reportId = item.report_id; // the card fetches the report again
      const ranking = Ranking.safeParse(item.ranking);
      if (ranking.success && ranking.data.length > 0) message.ranking = ranking.data;
    }
    if (item.role === "assistant" && item.send) message.outcome = sendOutcomeOf(item.send as JsonObject); // the banner again
    return [message];
  });
  const events = last.events as AdkEvent[];
  if (!last.running && advisorReply(events).confirmation) messages.push({ role: "assistant", ...buildReply(events) });
  return { sessionId, messages, waiting: last.running };
}
