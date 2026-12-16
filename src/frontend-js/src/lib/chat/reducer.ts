import { type AdkEvent, type SendOutcome, stepsOf, toolResults } from "../events";
import { stepLabel } from "./labels";
import type { ReplyBody } from "./reply";

/** One thing the agent did. `refused` is the harness step that refused the call, when it did. */
export type StepNote = { label: string; refused?: string };

export type ChatMessage = ReplyBody & {
  role: "user" | "assistant";
  /** What the agent did before answering, kept with the reply. */
  steps?: StepNote[];
  seconds?: number;
  /** The advisor's words after the user answered the approval request; the card is gone. */
  answer?: string;
  /** What became of the email after the user answered: sent, not sent and why, or rejected. */
  outcome?: SendOutcome;
  /** Why the answer to the approval request could not be sent; the card stays locked. */
  approvalError?: string;
};

export type LiveStep = StepNote & { tool: string; done: boolean };

const HARNESS_STEPS = ["validate", "auth", "scopes", "rate_limit", "audit", "execute"];

/** The harness step named in a tool result that is a refusal, or null when the call was not refused. A step we do not know is "the harness". */
function refusedAt(response: Record<string, unknown> | undefined): string | null {
  if (!response || response.error !== "denied_by_harness") return null;
  return typeof response.step === "string" && HARNESS_STEPS.includes(response.step) ? response.step : "the harness";
}

/** idle: free to type. sending: this page is running a turn. waiting: a turn from before is still running. */
export type Phase = "idle" | "sending" | "waiting";

export type ChatState = {
  sessionId: string | null;
  messages: ChatMessage[];
  phase: Phase;
  live: LiveStep[];
};

export type ChatAction =
  | { type: "session"; id: string }
  | { type: "begin" }
  | { type: "user"; text: string }
  | { type: "event"; event: AdkEvent }
  | { type: "reply"; body: ReplyBody; seconds: number | null }
  | { type: "fail"; text: string }
  | { type: "waiting" }
  | { type: "answering" }
  | { type: "answered"; index: number; text: string; outcome?: SendOutcome }
  | { type: "answer_failed"; index: number; text: string };

export const initialState = (init: Partial<ChatState> = {}): ChatState => ({
  sessionId: null,
  messages: [],
  phase: "idle",
  live: [],
  ...init,
});

export function reduce(state: ChatState, action: ChatAction): ChatState {
  switch (action.type) {
    case "session":
      return { ...state, sessionId: action.id };
    case "begin":
      return { ...state, phase: "sending", live: [] };
    case "waiting":
      return { ...state, phase: "waiting", live: [] };
    case "user":
      return { ...state, messages: [...state.messages, { role: "user", text: action.text }] };
    case "event": {
      let live = state.live;
      for (const [kind, tool] of stepsOf(action.event)) {
        const known = live.some((step) => step.tool === tool);
        if (kind === "call" && !known) live = [...live, { tool, label: stepLabel(tool), done: false }];
        else if (kind === "result" && known) {
          const refused = refusedAt(toolResults([action.event])[tool]);
          live = live.map((s) => (s.tool === tool ? { ...s, done: true, ...(refused ? { refused } : {}) } : s));
        }
      }
      return live === state.live ? state : { ...state, live };
    }
    case "reply": {
      const message: ChatMessage = { role: "assistant", ...action.body };
      if (action.seconds !== null) {
        message.seconds = action.seconds;
        message.steps = state.live.map(({ label, refused }) => (refused ? { label, refused } : { label }));
      }
      return { ...state, messages: [...state.messages, message], phase: "idle", live: [] };
    }
    case "answering":
      return { ...state, phase: "sending", live: [] };
    case "answered":
      return {
        ...state,
        phase: "idle",
        messages: state.messages.map((m, i) => (i === action.index ? { ...m, approval: undefined, answer: action.text, outcome: action.outcome } : m)),
      };
    case "answer_failed":
      return {
        ...state,
        phase: "idle",
        messages: state.messages.map((m, i) => (i === action.index ? { ...m, approvalError: action.text } : m)),
      };
    case "fail":
      return {
        ...state,
        messages: [...state.messages, { role: "assistant", text: action.text }],
        phase: "idle",
        live: [],
      };
  }
}

export const isPending = (state: ChatState) => state.phase !== "idle";
