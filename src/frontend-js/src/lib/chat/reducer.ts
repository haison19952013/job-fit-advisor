import { type AdkEvent, stepsOf } from "../events";
import { stepLabel } from "./labels";
import type { ReplyBody } from "./reply";

export type ChatMessage = ReplyBody & {
  role: "user" | "assistant";
  /** What the agent did before answering, kept with the reply. */
  steps?: string[];
  seconds?: number;
};

export type LiveStep = { tool: string; label: string; done: boolean };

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
  | { type: "waiting" };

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
        else if (kind === "result" && known) live = live.map((s) => (s.tool === tool ? { ...s, done: true } : s));
      }
      return live === state.live ? state : { ...state, live };
    }
    case "reply": {
      const message: ChatMessage = { role: "assistant", ...action.body };
      if (action.seconds !== null) {
        message.seconds = action.seconds;
        message.steps = state.live.map((step) => step.label);
      }
      return { ...state, messages: [...state.messages, message], phase: "idle", live: [] };
    }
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
