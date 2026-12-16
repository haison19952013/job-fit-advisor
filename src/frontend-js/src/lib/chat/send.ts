import { ApiProblem, type ChatApi } from "../browser";
import { type AttachChoice, type FileKind, KIND_TEXT, kindOf } from "./labels";
import type { ChatAction } from "./reducer";
import { TurnFailed } from "../sse";
import { buildReply, resumedReply } from "./reply";

/** One message the user is sending: their words, the files attached to it, and how to tell CV from JD. */
export type Outgoing = { text: string; files: File[]; choice: AttachChoice };

type Run = {
  api: ChatApi;
  sessionId: string | null;
  outgoing: Outgoing;
  dispatch: (action: ChatAction) => void;
  /** Called once when the chat has just been created, so the page can put its id in the address. */
  onSession: (id: string) => void;
  now?: () => number;
};

export const EMPTY_MESSAGE = "(empty message)";

/** What the user sees of their message: their words, then one line per attached file. */
export function shownText(text: string, notes: string[]): string {
  const shown = text + (text && notes.length ? "\n\n" : "") + notes.map((n) => `- attached ${n}\n`).join("");
  return shown || EMPTY_MESSAGE;
}

/** What is sent to the advisor: the words (or a stand-in) and the attachments, so it can tell which were attached now. */
export function sentText(text: string, notes: string[]): string {
  return (text || "I attached files.") + notes.map((n) => `\n[attached ${n}]`).join("");
}

const failureText = (error: unknown) => {
  // only our own fixed sentences and the stream's error code ever reach this: never a backend body
  if (error instanceof ApiProblem || error instanceof TurnFailed) return `Something went wrong: ${error.message}`;
  return "Something went wrong: the server could not be reached.";
};

/**
 * Send one message and run the turn, the way the Streamlit page does: the chat exists before the files
 * (they are attached to it), the user's message appears once the files are in, steps are shown as
 * the events arrive, and any failure ends as a message in the chat.
 */
export async function sendMessage({ api, sessionId, outgoing, dispatch, onSession, now = Date.now }: Run): Promise<void> {
  dispatch({ type: "begin" });
  try {
    let id = sessionId;
    if (id === null) {
      id = await api.createChat();
      dispatch({ type: "session", id });
      onSession(id);
    }
    const notes: string[] = [];
    for (const file of outgoing.files) {
      const kind: FileKind = kindOf(file.name, outgoing.choice);
      await api.upload(id, file, kind);
      notes.push(`${KIND_TEXT[kind]}: ${file.name}`);
    }
    dispatch({ type: "user", text: shownText(outgoing.text, notes) });
    const began = now();
    const events = await api.stream(id, sentText(outgoing.text, notes), (event) => dispatch({ type: "event", event }));
    dispatch({ type: "reply", body: buildReply(events), seconds: Math.round((now() - began) / 1000) });
  } catch (error) {
    dispatch({ type: "fail", text: failureText(error) });
  }
}

/**
 * Send the user's yes or no to the approval request in message `index`. The paused turn resumes and its last
 * words replace the card. A failure keeps the card locked (the answer may or may not have registered, so it is
 * never sent twice) and says what to do.
 */
export async function answerApproval(
  api: ChatApi,
  sessionId: string,
  index: number,
  callId: string,
  confirmed: boolean,
  dispatch: (action: ChatAction) => void,
): Promise<void> {
  dispatch({ type: "answering" });
  try {
    const { text, send } = await api.confirm(sessionId, callId, confirmed);
    // what happened comes from the send's own result; a "no" with no send is a rejection
    const outcome = send ?? (confirmed ? null : ({ status: "rejected" } as const));
    dispatch({ type: "answered", index, text: text || "(no answer)", ...(outcome ? { outcome } : {}) });
  } catch (error) {
    const why = error instanceof ApiProblem ? error.message : "The server could not be reached.";
    dispatch({
      type: "answer_failed",
      index,
      text: `${why} Reload this chat to see whether your answer was received, or check the Logs page.`,
    });
  }
}

/**
 * Check on a turn that was running when the page was left. Returns true while it is still running; when it
 * has finished, the reply (or the "ended without an answer" message) is dispatched and it returns false.
 */
export async function checkLastTurn(api: ChatApi, sessionId: string, dispatch: (a: ChatAction) => void): Promise<boolean> {
  try {
    const last = await api.lastTurn(sessionId);
    if (last.running) return true;
    dispatch({ type: "reply", body: resumedReply(last.events), seconds: null });
  } catch (error) {
    dispatch({ type: "fail", text: failureText(error) });
  }
  return false;
}
