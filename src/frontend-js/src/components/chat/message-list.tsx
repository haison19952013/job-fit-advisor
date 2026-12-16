import { ArrowRight, Ban, Brain, Check, CircleAlert, CircleCheck, Loader2, Mail, Search, Sparkles, Target } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import { ApprovalCard } from "@/components/chat/approval-card";
import { Markdown } from "@/components/chat/markdown";
import { RankingCard, ReportCard } from "@/components/chat/report-card";
import { Bubble, BubbleContent } from "@/components/ui/bubble";
import { Message, MessageAvatar, MessageContent } from "@/components/ui/message";
import { Pill } from "@/components/ui/pill";
import type { ChatApi } from "@/lib/browser";
import { GREETING } from "@/lib/chat/labels";
import type { SendOutcome } from "@/lib/events";
import type { ChatMessage, LiveStep, StepNote } from "@/lib/chat/reducer";
import type { Suggestion } from "@/lib/schemas";

/** A call the harness refused, in words: the step is one of the six known names (or "the harness"). */
function Refused({ step }: { step: string }) {
  return <Pill tone="danger">{step === "the harness" ? "Refused by the harness" : `Refused at ${step.replaceAll("_", " ")}`}</Pill>;
}

/**
 * What became of the email after the user's answer, from the send's own result (code), not from the
 * advisor's words: sent, not sent and why, or rejected. It stays in the chat as the visible record.
 */
function SendResult({ outcome, sessionId }: { outcome: SendOutcome; sessionId: string | null }) {
  const sent = outcome.status === "sent";
  const failed = outcome.status === "failed";
  const Icon = sent ? CircleCheck : failed ? CircleAlert : Ban;
  const title = sent
    ? outcome.to
      ? `Email sent to ${outcome.to}`
      : "Email sent"
    : failed
      ? "Email not sent"
      : "Draft rejected";
  const detail = sent
    ? "Your approval was used once. This send is recorded in the Logs."
    : failed
      ? outcome.why
      : "Nothing was sent.";
  return (
    <div
      role="status"
      className={`flex items-start gap-3 rounded-2xl border px-4 py-3 shadow-sm ${
        sent ? "border-ok/30 bg-ok/10" : failed ? "border-danger/30 bg-danger/10" : "border-border bg-card"
      }`}
    >
      <Icon className={`mt-0.5 size-5 shrink-0 ${sent ? "text-ok" : failed ? "text-danger" : "text-muted-foreground"}`} aria-hidden="true" />
      <div className="text-sm">
        <p className="font-medium">{title}</p>
        <p className="text-muted-foreground">
          {detail}
          {sessionId && outcome.status !== "rejected" && (
            <>
              {" "}
              <Link href={`/logs?session=${sessionId}`} className="underline underline-offset-2 hover:text-foreground">
                View in Logs
              </Link>
            </>
          )}
        </p>
      </div>
    </div>
  );
}

function Steps({ steps, seconds, sessionId }: { steps: StepNote[]; seconds: number; sessionId: string | null }) {
  return (
    <details className="group text-xs text-muted-foreground">
      <summary className="inline-flex cursor-pointer items-center gap-1.5 rounded-full bg-muted px-2.5 py-1 select-none hover:text-foreground">
        <Check className="size-3.5 text-ok" aria-hidden="true" />
        Worked for {seconds} s
      </summary>
      <ul className="mt-2 space-y-1.5 border-l border-border pl-4">
        {steps.map((step) => (
          <li key={step.label} className="flex flex-wrap items-center gap-2">
            <span>{step.label}</span>
            {step.refused && <Refused step={step.refused} />}
          </li>
        ))}
      </ul>
      {sessionId && (
        <Link href={`/logs?session=${sessionId}`} className="mt-2 inline-block text-primary underline underline-offset-2">
          View in Logs
        </Link>
      )}
    </details>
  );
}

/** The tools the agent has started in this turn, each with a spinner until its result is in. */
export function LiveSteps({ steps }: { steps: LiveStep[] }) {
  return (
    <div className="space-y-2 rounded-2xl border border-border bg-card px-4 py-3 text-sm shadow-sm" aria-live="polite">
      <p className="flex items-center gap-2 font-medium">
        <Loader2 className="size-4 animate-spin text-primary motion-reduce:animate-none" aria-hidden="true" />
        {steps.length === 0 ? "Thinking" : "Working"}
      </p>
      <ul className="space-y-1 border-l border-border pl-4 text-muted-foreground">
        {steps.map((step) => (
          <li key={step.tool} className="flex flex-wrap items-center gap-2">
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
          className="inline-flex items-center gap-1.5 rounded-full border border-primary/30 bg-primary/5 px-3.5 py-1.5 text-sm text-primary transition-colors hover:bg-primary/10"
        >
          {step.label}
          <ArrowRight className="size-3.5" aria-hidden="true" />
        </button>
      ))}
    </div>
  );
}

const EXAMPLES = [
  { icon: Target, title: "Score my CV against jobs", text: "Score my CV against the job descriptions I attached." },
  { icon: Search, title: "Research a company", text: "Research the company behind the job before I apply." },
  { icon: Brain, title: "What do you remember?", text: "What do you remember about me?" },
  { icon: Mail, title: "Help me apply", text: "Help me apply to the best matching job." },
];

/** What a new chat shows: what the advisor does and four things to start with (a click fills the message box). */
function Welcome({ onExample }: { onExample: (text: string) => void }) {
  return (
    <section aria-label="Welcome" className="space-y-6 py-6 sm:py-10">
      <div className="space-y-3 text-center">
        <div className="mx-auto flex size-12 items-center justify-center rounded-2xl bg-primary/10 text-primary">
          <Sparkles className="size-6" aria-hidden="true" />
        </div>
        <h2 className="text-xl font-semibold tracking-tight sm:text-2xl">Find where you fit</h2>
        <div className="mx-auto max-w-md text-muted-foreground">
          <Markdown>{GREETING}</Markdown>
        </div>
      </div>
      <ul className="mx-auto grid max-w-2xl gap-3 sm:grid-cols-2" aria-label="Ideas to start with">
        {EXAMPLES.map(({ icon: Icon, title, text }) => (
          <li key={title}>
            <button
              type="button"
              onClick={() => onExample(text)}
              className="flex h-full w-full items-start gap-3 rounded-2xl border border-border bg-card p-4 text-left shadow-sm transition hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-md motion-reduce:transform-none"
            >
              <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <Icon className="size-4" aria-hidden="true" />
              </span>
              <span>
                <span className="block text-sm font-medium">{title}</span>
                <span className="mt-0.5 block text-xs text-muted-foreground">{text}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
      <p className="text-center text-xs text-muted-foreground">I never send an email without your approval.</p>
    </section>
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
  /** A starter idea was chosen: it goes into the message box. */
  onExample: (text: string) => void;
  sessionId: string | null;
  api?: ChatApi;
};

export function MessageList({ messages, live, waiting, pending, onPick, onAnswer, onExample, sessionId, api }: Props) {
  const last = messages.length - 1;
  return (
    <div className="space-y-5" aria-live="polite" aria-relevant="additions">
      {messages.length === 0 && !live && !waiting && <Welcome onExample={onExample} />}
      {messages.map((message, index) =>
        message.role === "user" ? (
          <Message key={index} align="end">
            <MessageContent>
              <p className="sr-only">You</p>
              <Bubble align="end" variant="default">
                <BubbleContent className="px-4 py-2.5 whitespace-pre-wrap">{message.text}</BubbleContent>
              </Bubble>
            </MessageContent>
          </Message>
        ) : (
          <Advisor key={index}>
            {message.steps && message.seconds !== undefined && (
              <Steps steps={message.steps} seconds={message.seconds} sessionId={sessionId} />
            )}
            <div className="rounded-2xl border border-border bg-card px-4 py-3 shadow-sm">
              <Markdown>{message.text}</Markdown>
            </div>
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
            {message.outcome ? (
              <SendResult outcome={message.outcome} sessionId={sessionId} />
            ) : (
              message.answer && (
                <div className="rounded-2xl border border-border bg-card px-4 py-3 shadow-sm">
                  <Markdown>{message.answer}</Markdown>
                </div>
              )
            )}
            {message.suggestions && index === last && !pending && (
              <SuggestionButtons suggestions={message.suggestions} onPick={onPick} />
            )}
          </Advisor>
        ),
      )}
      {live && (
        <Advisor>
          <LiveSteps steps={live} />
        </Advisor>
      )}
      {waiting && (
        <Advisor>
          <p
            className="flex items-center gap-2 rounded-2xl border border-border bg-card px-4 py-3 text-sm text-muted-foreground shadow-sm"
            role="status"
          >
            <Loader2 className="size-4 animate-spin text-primary motion-reduce:animate-none" aria-hidden="true" />
            Still working on your last message...
          </p>
        </Advisor>
      )}
    </div>
  );
}

/** The advisor's side of the conversation: its mark, then what it said and showed. */
function Advisor({ children }: { children: ReactNode }) {
  return (
    <Message>
      <MessageAvatar className="size-8 min-w-8 self-start bg-primary/10 text-primary">
        <Sparkles className="size-4" aria-hidden="true" />
      </MessageAvatar>
      <MessageContent className="gap-3">
        <p className="sr-only">Advisor</p>
        {children}
      </MessageContent>
    </Message>
  );
}
