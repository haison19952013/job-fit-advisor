"use client";

import { useEffect, useRef, useState } from "react";

import { Markdown } from "@/components/chat/markdown";
import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { type ChatApi, chatApi } from "@/lib/browser";
import type { ApprovalView } from "@/lib/schemas";

type Loaded = { view: ApprovalView } | { none: true };

/** Whole seconds left until `expiresAt`, counting down once a second; display only (the backend decides). */
export function useSecondsLeft(expiresAt: string | null): number | null {
  const target = expiresAt ? Date.parse(expiresAt) : Number.NaN;
  // The clock is state and the seconds are worked out from it while rendering, so the first render after the
  // approval has loaded already shows a countdown (it is corrected by the effect straight after).
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (Number.isNaN(target)) return;
    const tick = () => setNow(Date.now());
    tick();
    const timer = setInterval(tick, 1000);
    return () => clearInterval(timer);
  }, [target]);
  return Number.isNaN(target) ? null : Math.ceil((target - now) / 1000);
}

export const clock = (seconds: number) =>
  `${Math.floor(Math.max(seconds, 0) / 60)}:${String(Math.max(seconds, 0) % 60).padStart(2, "0")}`;

type Props = {
  approval: { job: string; callId: string | null; approvalId: string | null };
  /** The advisor's words when it paused (shown when there is no draft). */
  text: string;
  /** Set when the answer could not be sent: the card stays locked. */
  error?: string;
  /** A turn is running (this card's own answer, for one). */
  busy: boolean;
  onAnswer: (confirmed: boolean) => void;
  api?: ChatApi;
};

/**
 * The approval request: what would be sent, to whom, and the only place that can approve it. The draft is
 * shown as plain text (it was written by a model that read untrusted documents). Both buttons lock on the
 * first click, and a failed answer is never sent again.
 */
export function ApprovalCard({ approval, text, error, busy, onAnswer, api = chatApi }: Props) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const answered = useRef(false);

  useEffect(() => {
    if (!approval.approvalId) return;
    let current = true;
    api
      .approval(approval.approvalId)
      .then((view) => current && setLoaded({ view }))
      .catch(() => current && setLoaded({ none: true }));
    return () => {
      current = false;
    };
  }, [api, approval.approvalId]);

  const view = loaded && "view" in loaded ? loaded.view : null;
  const left = useSecondsLeft(view?.expires_at ?? null);
  const expired = view !== null && (view.status === "expired" || (left !== null && left <= 0));

  const frame = "space-y-3 rounded-2xl border border-warn/40 bg-card p-4 shadow-sm";
  if (!approval.approvalId || !approval.callId) {
    return (
      <div className={frame}>
        <p className="text-sm">This approval request cannot be answered from here. Check the Logs page.</p>
      </div>
    );
  }
  if (loaded === null) {
    return (
      <div className={frame} role="status">
        <p className="text-sm text-muted-foreground">Loading the draft...</p>
      </div>
    );
  }
  if (!view || !view.draft) {
    return (
      <div className={frame}>
        <Markdown>{text || "No draft was produced."}</Markdown>
      </div>
    );
  }

  const { draft } = view;
  const decided = view.status === "used" || view.status === "rejected";
  const locked = busy || Boolean(error) || decided;
  const answer = (confirmed: boolean) => {
    if (answered.current || locked) return;
    answered.current = true; // before the next render: a double click must not send twice
    onAnswer(confirmed);
  };

  return (
    <div className={frame}>
      <p className="text-sm font-medium">
        Waiting for your approval to apply to <em>{approval.job}</em>
      </p>
      <dl className="space-y-1 text-sm">
        <div className="flex gap-2">
          <dt className="font-medium">To:</dt>
          <dd className="break-all">{draft.to}</dd>
        </div>
        <div className="flex gap-2">
          <dt className="font-medium">Subject:</dt>
          <dd className="break-words">{draft.subject}</dd>
        </div>
      </dl>
      <pre className="max-h-72 overflow-auto rounded-lg bg-muted p-3 text-sm break-words whitespace-pre-wrap">{draft.body}</pre>

      <p className="text-xs text-muted-foreground" aria-live="off">
        {decided ? (
          <Pill tone="muted">already answered</Pill>
        ) : expired ? (
          <Pill tone="warn">expired: it can no longer be approved</Pill>
        ) : left !== null ? (
          <>Expires in {clock(left)}</>
        ) : null}
      </p>

      <div className="flex flex-wrap gap-2">
        <Button disabled={locked || expired} onClick={() => answer(true)}>
          Approve and send
        </Button>
        <Button variant="outline" disabled={locked} onClick={() => answer(false)}>
          Reject
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-sm text-danger">
          {error}
        </p>
      )}
    </div>
  );
}
