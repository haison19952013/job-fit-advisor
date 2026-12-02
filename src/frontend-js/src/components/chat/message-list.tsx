import { Check, Loader2 } from "lucide-react";
import Link from "next/link";

import { Markdown } from "@/components/chat/markdown";
import { RankingCard, ReportCard } from "@/components/chat/report-card";
import { ApprovalCard } from "@/components/chat/approval-card";
import { Pill } from "@/components/ui/pill";
import type { ChatApi } from "@/lib/browser";
import { GREETING } from "@/lib/chat/labels";
import type { ChatMessage, LiveStep, StepNote } from "@/lib/chat/reducer";
import type { Suggestion } from "@/lib/schemas";

/** A call the harness refused, in words: the step is one of the six known names (or "the harness"). */
function Refused({ step }: { step: string }) {
  return <Pill tone="danger">{step === "the harness" ? "Refused by the harness" : `Refused at ${step.replaceAll("_", " ")}`}</Pill>;
}

function Steps({ steps, seconds, sessionId }: { steps: StepNote[]; seconds: number; sessionId: string | null }) {
  return (
    <details className="text-xs text-muted-foreground">
      <summary className="cursor-pointer">Worked for {seconds} s</summary>
      <ul className="mt-1 space-y-1 pl-5">
        {steps.map((step) => (
          <li key={step.label} className="flex flex-wrap items-center gap-2">
            <span>{step.label}</span>
            {step.refused && <Refused step={step.refused} />}
          </li>
        ))}
      </ul>
      {sessionId && (
        <Link href={`/logs?session=${sessionId}`} className="mt-1 inline-block underline underline-offset-2">
          View in Logs
        </Link>
      )}
    </details>
  );
}

/** The tools the agent has started in this turn, each with a spinner until its result is in. */
export function LiveSteps({ steps }: { steps: LiveStep[] }) {
  return (
    <div className="space-y-1 text-sm text-muted-foreground" aria-live="polite">
      <p className="flex items-center gap-2">
        <Loader2 className="size-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
        {steps.length === 0 ? "Thinking" : "Working"}
      </p>
      <ul className="space-y-0.5 pl-6">
        {steps.map((step) => (
          <li key={step.tool} className="flex items-center gap-2">
            {step.done ? (
              <Check className="size-3.5 text-ok" aria-hidden="true" />
            ) : (
              <Loader2 className="size-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
            )}
            <span>{step.label}</span>
            {step.refused && <Refused step={step.refused} />}
            <span className="sr-only">{step.done ? "done" : "running"}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function SuggestionButtons({ suggestions, onPick }: { suggestions: Suggestion[]; onPick: (query: string) => void }) {
  return (
    <div className="flex flex-wrap gap-2" role="group" aria-label="Suggested next steps">
      {suggestions.map((step, index) => (
        <button
          key={`${step.label}-${index}`}
          type="button"
          title={step.query} // the full message a click sends, so the label cannot hide it
          aria-label={`${step.label}: sends "${step.query}"`}
          onClick={() => onPick(step.query)}
          className="rounded-full border border-border bg-card px-3 py-1 text-sm hover:bg-muted"
        >
          {step.label}
        </button>
      ))}
    </div>
  );
}

type Props = {
  messages: ChatMessage[];
  live: LiveStep[] | null; // this page's own running turn
  waiting: boolean; // a turn from before is still running
  pending: boolean;
  onPick: (query: string) => void;
  /** The user's yes or no to the approval request in message `index`. */
  onAnswer: (index: number, callId: string, confirmed: boolean) => void;
  sessionId: string | null;
  api?: ChatApi;
};

export function MessageList({ messages, live, waiting, pending, onPick, onAnswer, sessionId, api }: Props) {
  const last = messages.length - 1;
  return (
    <div className="space-y-4" aria-live="polite" aria-relevant="additions">
      {messages.length === 0 && <Bubble role="assistant">{<Markdown>{GREETING}</Markdown>}</Bubble>}
      {messages.map((message, index) => (
        <Bubble key={index} role={message.role}>
          {message.steps && message.seconds !== undefined && <Steps steps={message.steps} seconds={message.seconds} sessionId={sessionId} />}
          {message.role === "user" ? (
            <p className="whitespace-pre-wrap break-words text-sm">{message.text}</p>
          ) : (
            <Markdown>{message.text}</Markdown>
          )}
          {message.ranking && <RankingCard ranking={message.ranking} />}
          {message.reportId && <ReportCard reportId={message.reportId} api={api} />}
          {message.approval && (
            <ApprovalCard
              approval={message.approval}
              text={message.text}
              error={message.approvalError}
              busy={pending}
              onAnswer={(confirmed) => message.approval?.callId && onAnswer(index, message.approval.callId, confirmed)}
              api={api}
            />
          )}
          {message.answer && (
            <div className="rounded-xl border border-border bg-card p-4">
              <Markdown>{message.answer}</Markdown>
            </div>
          )}
          {message.suggestions && index === last && !pending && (
            <SuggestionButtons suggestions={message.suggestions} onPick={onPick} />
          )}
        </Bubble>
      ))}
      {live && (
        <Bubble role="assistant">
          <LiveSteps steps={live} />
        </Bubble>
      )}
      {waiting && (
        <Bubble role="assistant">
          <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
            <Loader2 className="size-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
            Still working on your last message...
          </p>
        </Bubble>
      )}
    </div>
  );
}

function Bubble({ role, children }: { role: "user" | "assistant"; children: React.ReactNode }) {
  const you = role === "user";
  return (
    <article className={you ? "flex justify-end" : "flex"}>
      <div
        className={
          you
            ? "max-w-[85%] space-y-2 rounded-2xl rounded-br-sm bg-muted px-4 py-2.5"
            : "w-full max-w-full space-y-2 py-1"
        }
      >
        <p className="sr-only">{you ? "You" : "Advisor"}</p>
        {children}
      </div>
    </article>
  );
}
