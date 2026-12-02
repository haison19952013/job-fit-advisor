"use client";

import { useCallback, useEffect, useReducer, useRef } from "react";

import { Composer } from "@/components/chat/composer";
import { MessageList } from "@/components/chat/message-list";
import { type ChatApi, chatApi } from "@/lib/browser";
import { type ChatMessage, initialState, isPending, reduce } from "@/lib/chat/reducer";
import { answerApproval, checkLastTurn, type Outgoing, sendMessage } from "@/lib/chat/send";
import { publish } from "@/lib/chat/session-store";

export type ChatInit = { sessionId: string | null; messages: ChatMessage[]; waiting: boolean };

const POLL_MS = 3000;

/**
 * One chat. The state lives in a reducer (`lib/chat/reducer.ts`); this component only connects it to the
 * server (`lib/chat/send.ts`), to the address bar and to the sidebar.
 */
export function ChatView({ init, api = chatApi }: { init: ChatInit; api?: ChatApi }) {
  const [state, dispatch] = useReducer(reduce, init, (i) =>
    initialState({ sessionId: i.sessionId, messages: i.messages, phase: i.waiting ? "waiting" : "idle" }),
  );
  const pending = isPending(state);
  const bottom = useRef<HTMLDivElement>(null);
  const wasPending = useRef(pending);

  // tell the sidebar: locked while a turn runs, and the list of chats is read again when one ends
  useEffect(() => {
    publish({ busy: pending, activeId: state.sessionId, listChanged: wasPending.current && !pending });
    wasPending.current = pending;
  }, [pending, state.sessionId]);
  useEffect(() => () => publish({ busy: false, activeId: null }), []);

  // a turn from before the page was left: look every few seconds until it has finished
  const waitingFor = state.phase === "waiting" ? state.sessionId : null;
  useEffect(() => {
    if (!waitingFor) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      const running = await checkLastTurn(api, waitingFor, dispatch);
      if (running && !stopped) timer = setTimeout(tick, POLL_MS);
    };
    void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [api, waitingFor]);

  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: "end", behavior: "smooth" });
  }, [state.messages.length, state.live.length]);

  const send = useCallback(
    (outgoing: Outgoing) => {
      if (isPending(state)) return;
      void sendMessage({
        api,
        sessionId: state.sessionId,
        outgoing,
        dispatch,
        // the chat's id goes into the address, so a reload opens it again (no navigation: the stream keeps running)
        onSession: (id) => {
          window.history.replaceState(null, "", `/chat/${id}`);
          publish({ activeId: id, listChanged: true });
        },
      });
    },
    [api, state],
  );

  // a next-step button sends its message exactly as the advisor offered it
  const pick = useCallback((query: string) => send({ text: query, files: [], choice: "auto" }), [send]);

  const answer = useCallback(
    (index: number, callId: string, confirmed: boolean) => {
      if (state.sessionId && !isPending(state)) void answerApproval(api, state.sessionId, index, callId, confirmed, dispatch);
    },
    [api, state],
  );

  return (
    <div className="mx-auto flex min-h-[calc(100dvh-5rem)] max-w-3xl flex-col gap-4">
      <header>
        <h1 className="text-2xl font-semibold">Job-fit advisor</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Attach your CV and the job descriptions to the chat, then ask me to score them. I never send an email without
          your approval.
        </p>
      </header>
      <div className="flex-1">
        <MessageList
          messages={state.messages}
          live={state.phase === "sending" ? state.live : null}
          waiting={state.phase === "waiting"}
          pending={pending}
          onPick={pick}
          onAnswer={answer}
          sessionId={state.sessionId}
          api={api}
        />
        <div ref={bottom} />
      </div>
      <div className="sticky bottom-0 bg-background pt-2 pb-4">
        <Composer disabled={pending} onSend={send} />
      </div>
    </div>
  );
}
