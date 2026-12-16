import { type JsonObject, sendOutcomeOf } from "../events";
import { type MessageItem, Ranking } from "../schemas";
import type { ChatMessage } from "./reducer";

/** The agent the user talks to; anything else in the log (the Application or Research agent) is a helper. */
export const CHAT_AGENT_NAME = "advisor";

type Carried = Pick<ChatMessage, "reportId" | "ranking" | "outcome">;

function extras(item: MessageItem): Carried {
  const out: Carried = {};
  if (item.report_id) {
    out.reportId = item.report_id; // the card fetches the report again
    const ranking = Ranking.safeParse(item.ranking);
    if (ranking.success && ranking.data.length > 0) out.ranking = ranking.data;
  }
  if (item.send) out.outcome = sendOutcomeOf(item.send as JsonObject); // the banner again
  return out;
}

/**
 * The chat as the page draws it, from the log's messages. The user sees one voice: the advisor's. What a helper
 * agent said is left out (the Logs page keeps it), and the report card or send banner that came with it moves to
 * the advisor's next answer. If the advisor never answered after it, the helper's words stay, so nothing is lost.
 */
export function chatMessagesOf(items: MessageItem[]): ChatMessage[] {
  const messages: ChatMessage[] = [];
  let carry: Carried = {};
  let skipped = "";
  for (const item of items) {
    const helper = item.role === "assistant" && !!item.author && item.author !== CHAT_AGENT_NAME;
    if (item.role === "user") {
      if (Object.keys(carry).length > 0) messages.push({ role: "assistant", text: skipped, ...carry });
      carry = {};
      skipped = "";
      messages.push({ role: "user", text: item.text });
    } else if (helper) {
      carry = { ...carry, ...extras(item) };
      skipped = item.text;
    } else {
      messages.push({ role: "assistant", text: item.text, ...carry, ...extras(item) });
      carry = {};
      skipped = "";
    }
  }
  if (Object.keys(carry).length > 0) messages.push({ role: "assistant", text: skipped, ...carry });
  return messages;
}
