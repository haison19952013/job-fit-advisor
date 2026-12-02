import "server-only";

import { type ZodType, ZodError } from "zod";

import {
  type ApprovalItem,
  ApprovalList,
  ChatList,
  ChatLog,
  type ChatSummary,
  LastTurn,
  type Note,
  NoteList,
  type ToolCallItem,
  ToolCallList,
} from "../schemas";
import { backendFetch } from "./backend";
import { isSessionId } from "./guard";

/**
 * The backend's read routes, for pages that render on the server (the browser never sees the key).
 * Each answer is checked against its schema: a backend that answers with something else is an error
 * the page can show, not a half-drawn page.
 */

export class BackendError extends Error {
  constructor(
    public readonly status: number,
    message?: string,
  ) {
    super(message ?? `the backend answered ${status}`);
    this.name = "BackendError";
  }
}

async function read<T>(path: string, schema: ZodType<T>): Promise<T> {
  const response = await backendFetch(path);
  if (!response.ok) throw new BackendError(response.status);
  try {
    return schema.parse(await response.json());
  } catch (error) {
    if (error instanceof ZodError || error instanceof SyntaxError) {
      throw new BackendError(502, `the backend's answer to ${path.split("?")[0]} was not what this page expects`);
    }
    throw error;
  }
}

export const listChats = (): Promise<ChatSummary[]> => read("/logs/chats", ChatList);

export function chatLog(sessionId: string): Promise<ChatLog> {
  if (!isSessionId(sessionId)) return Promise.reject(new BackendError(404));
  return read(`/logs/chats/${sessionId}`, ChatLog);
}

export const recentToolCalls = (limit: number): Promise<ToolCallItem[]> =>
  read(`/logs/tool-calls?limit=${Math.max(1, Math.min(Math.trunc(limit), 500))}`, ToolCallList);

export const listApprovals = (): Promise<ApprovalItem[]> => read("/approvals", ApprovalList);

export const listNotes = (): Promise<Note[]> => read("/memory", NoteList);

/** The advisor's chat agent. The browser never names an agent: every chat route uses this one. */
export const CHAT_AGENT = "advisor";

export function lastTurn(sessionId: string): Promise<LastTurn> {
  if (!isSessionId(sessionId)) return Promise.reject(new BackendError(404));
  return read(`/ai/sessions/${sessionId}?agent=${CHAT_AGENT}`, LastTurn);
}
