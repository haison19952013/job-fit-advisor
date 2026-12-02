import "server-only";

import {
  ALL,
  type LogParams,
  applyFilters,
  chatsWithApproval,
  minutesOf,
  mixedView,
} from "../logs";
import type { ChatSummary, TimelineItem } from "../schemas";
import { chatLog, listApprovals, listChats, recentToolCalls } from "./api";

/** The newest tool calls the "All chats" view reads. */
export const RECENT_CALLS = 200;

export type LogsView = {
  /** the chats the Session menu offers (all of them, or only those with an approval) */
  offered: ChatSummary[];
  /** the chat being shown, or null for "All chats" */
  chat: ChatSummary | null;
  items: TimelineItem[];
  /** `items` after the filters */
  visible: TimelineItem[];
  /** the minutes that have records, for the "Created from" menu */
  minutes: string[];
  /** older tool calls of the chat were left out */
  truncated: boolean;
  user: string;
};

/**
 * What the Logs page shows for a set of filters. A chat that is not on offer (filtered out by "only
 * sessions with an approval", or an id that is not one of the user's chats) falls back to "All
 * chats", as the Streamlit page's selectbox does.
 */
export async function loadLogsView(params: LogParams): Promise<LogsView> {
  const [chats, approvals] = await Promise.all([listChats(), listApprovals()]);
  const withApproval = chatsWithApproval(approvals);
  const offered = params.approvals ? chats.filter((chat) => withApproval.has(chat.session_id)) : chats;
  const chat = params.session === ALL ? null : (offered.find((c) => c.session_id === params.session) ?? null);

  const log = chat ? await chatLog(chat.session_id) : null;
  const items = log ? log.timeline : mixedView(await recentToolCalls(RECENT_CALLS), approvals);
  return {
    offered,
    chat,
    items,
    visible: applyFilters(items, { from: params.from, problems: params.problems }),
    minutes: minutesOf(items),
    truncated: log?.truncated ?? false,
    user: chats[0]?.user ?? "",
  };
}
