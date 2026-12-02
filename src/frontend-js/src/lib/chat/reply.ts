import { type AdkEvent, advisorReply, toolResults } from "../events";
import { Ranking, type RankingRow, Suggestions, type Suggestion } from "../schemas";

/** What the page draws for one advisor reply (everything but the steps and the time, which the turn knows). */
export type ReplyBody = {
  text: string;
  reportId?: string;
  ranking?: RankingRow[];
  /** The Application agent paused the turn for the user's approval; `job` is what it is for. */
  approval?: { job: string };
  suggestions?: Suggestion[];
};

export const NO_ANSWER_AFTER_RESTART =
  "That message ended without an answer (the server may have restarted or the turn took too long). Please ask again.";

const WAITING_TEXT = "I wrote your application. It is waiting for your approval.";

/**
 * The advisor's reply from the turn's events, in the order of the Streamlit page: its own words, else
 * the approval notice, else the model error, else "(no answer)".
 */
export function buildReply(events: AdkEvent[]): ReplyBody {
  const turn = advisorReply(events);
  const reply: ReplyBody = {
    text: turn.text || (turn.confirmation ? WAITING_TEXT : turn.error ? modelErrorText(turn.error) : "(no answer)"),
  };
  if (typeof turn.report_id === "string" && turn.report_id) reply.reportId = turn.report_id;
  const ranking = Ranking.safeParse(toolResults(events).score_jobs?.ranking);
  if (ranking.success && ranking.data.length > 0) reply.ranking = ranking.data;
  if (turn.confirmation) {
    reply.approval = { job: typeof turn.apply_name === "string" && turn.apply_name ? turn.apply_name : "this job" };
  }
  const suggestions = Suggestions.safeParse(turn.suggestions);
  if (suggestions.success && suggestions.data.length > 0) reply.suggestions = suggestions.data;
  return reply;
}

const modelErrorText = (code: string) => `The model returned no answer (${code}). Please try again or rephrase.`;

/** The reply of a turn found again after the page was left: nothing at all means it never finished. */
export function resumedReply(events: AdkEvent[]): ReplyBody {
  const turn = advisorReply(events);
  if (!turn.text && !turn.report_id && !turn.confirmation) return { text: NO_ANSWER_AFTER_RESTART };
  return buildReply(events);
}
