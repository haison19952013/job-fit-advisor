/**
 * Calls the page itself makes to this app's own routes (never to the backend: the key lives on the
 * server). Every call that changes something carries `X-Requested-With`, which the server requires:
 * a page on another site cannot send it without a cross-site preflight that this app never answers.
 */

import type { AdkEvent, SendOutcome } from "./events";
import { ApprovalView } from "./schemas";
import { readTurn } from "./sse";

export const REQUESTED_WITH = { "X-Requested-With": "job-fit-web" } as const;

export type Outcome = { ok: true } | { ok: false; message: string };

/** The answer to an approval request: the advisor's last words, and what the send itself returned (null: it did not try). */
export type ConfirmAnswer = { text: string; send: SendOutcome | null };

const FALLBACK = "Something went wrong. Please try again.";

async function messageOf(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (typeof body === "object" && body !== null && "error" in body && typeof body.error === "string") {
      return body.error;
    }
  } catch {
    // not JSON: use the fixed sentence
  }
  return FALLBACK;
}

/** Delete one long-term note. */
export async function deleteNote(id: string): Promise<Outcome> {
  try {
    const response = await fetch(`/api/memory/${encodeURIComponent(id)}`, { method: "DELETE", headers: REQUESTED_WITH });
    return response.ok ? { ok: true } : { ok: false, message: await messageOf(response) };
  } catch {
    return { ok: false, message: "The server could not be reached." };
  }
}

// ---- chat ----------------------------------------------------------------------------------------

/** A failed call to this app's own routes. `message` is one of the server's fixed sentences. */
export class ApiProblem extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
    this.name = "ApiProblem";
  }
}

async function ok(response: Response): Promise<Response> {
  if (!response.ok) throw new ApiProblem(await messageOf(response), response.status);
  return response;
}

async function call(input: string, init?: RequestInit): Promise<Response> {
  try {
    return await ok(await fetch(input, init));
  } catch (error) {
    if (error instanceof ApiProblem) throw error;
    throw new ApiProblem("The server could not be reached.", 0);
  }
}

export type LastTurnAnswer = { running: boolean; events: AdkEvent[] };

/** What the chat needs from this app's own routes. A type of its own so tests can stand in for the server. */
export type ChatApi = {
  createChat(): Promise<string>;
  upload(sessionId: string, file: File, kind: "cv" | "jd"): Promise<void>;
  /** Send a message; every event goes to `onEvent` as it arrives; the events are returned at the end. */
  stream(sessionId: string, message: string, onEvent: (event: AdkEvent) => void): Promise<AdkEvent[]>;
  lastTurn(sessionId: string): Promise<LastTurnAnswer>;
  /** What the approval request would send, and whether it is still pending. */
  approval(approvalId: string): Promise<ApprovalView>;
  /** The user's yes or no to the request the chat is paused on; returns the advisor's last words. */
  confirm(sessionId: string, callId: string, confirmed: boolean): Promise<ConfirmAnswer>;
  report(reportId: string): Promise<string>;
};

const JSON_HEADERS = { ...REQUESTED_WITH, "content-type": "application/json" };

export const chatApi: ChatApi = {
  async createChat() {
    const body: unknown = await (await call("/api/chat", { method: "POST", headers: REQUESTED_WITH })).json();
    if (typeof body === "object" && body !== null && "session_id" in body && typeof body.session_id === "string") {
      return body.session_id;
    }
    throw new ApiProblem("Something went wrong. Please try again.", 502);
  },
  async upload(sessionId, file, kind) {
    const form = new FormData();
    form.set("file", file, file.name);
    await call(`/api/chat/${sessionId}/files?kind=${kind}`, { method: "POST", headers: REQUESTED_WITH, body: form });
  },
  async stream(sessionId, message, onEvent) {
    const response = await call(`/api/chat/${sessionId}/turn`, {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ message }),
    });
    if (!response.body) throw new ApiProblem("Something went wrong. Please try again.", 502);
    return readTurn(response.body, onEvent);
  },
  async lastTurn(sessionId) {
    const body = (await (await call(`/api/chat/${sessionId}/last-turn`)).json()) as LastTurnAnswer;
    return { running: body.running, events: body.events };
  },
  async approval(approvalId) {
    return ApprovalView.parse(await (await call(`/api/approvals/${encodeURIComponent(approvalId)}`)).json());
  },
  async confirm(sessionId, callId, confirmed) {
    // one attempt only: a second answer would be a second decision
    const response = await call(`/api/chat/${sessionId}/confirm`, {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ call_id: callId, confirmed }),
    });
    const body = (await response.json()) as { text?: unknown; send?: unknown } | null;
    const send = body?.send as SendOutcome | null | undefined;
    return {
      text: typeof body?.text === "string" ? body.text : "",
      send: send && (send.status === "sent" || send.status === "failed") ? send : null,
    };
  },
  async report(reportId) {
    return (await call(`/api/reports/${reportId}`)).text();
  },
};

export type RecentChat = { id: string; created: string; title: string };

export async function recentChats(): Promise<RecentChat[]> {
  return (await (await call("/api/chats")).json()) as RecentChat[];
}
