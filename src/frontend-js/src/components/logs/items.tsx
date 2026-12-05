import { Bot, ShieldCheck, User, Wrench } from "lucide-react";
import Link from "next/link";

import { StepBadges } from "@/components/harness/step-badges";
import { LocalTime } from "@/components/local-time";
import { Pill } from "@/components/ui/pill";
import { APPROVAL_TEXT, APPROVAL_TONE, type Tone, argsLine, logHref, verdict } from "@/lib/logs";
import type { ApprovalItem, MessageItem, TimelineItem, ToolCallItem } from "@/lib/schemas";
import { cn } from "@/lib/utils";

/** The colour of a card's left edge says how the call went; the pill beside the title says it in words. */
const STRIPE: Record<Tone, string> = {
  ok: "border-l-ok",
  warn: "border-l-warn",
  danger: "border-l-danger",
  muted: "border-l-border",
};

/**
 * One record of the Logs page. Everything here is text we did not write (tool names, arguments,
 * chat words), so it is only ever rendered as text, never as markup, a link or a colour.
 */

function ChatLink({ session }: { session: string | null }) {
  if (!session) return <span className="text-muted-foreground">no chat recorded</span>;
  return (
    <Link
      href={logHref({ session, from: undefined, problems: false, approvals: false })}
      className="font-mono text-xs text-muted-foreground underline-offset-2 hover:underline"
    >
      chat {session.slice(0, 8)}
    </Link>
  );
}

export function MessageRow({ item }: { item: MessageItem }) {
  const you = item.role === "user";
  return (
    <article className={cn("rounded-2xl border border-border p-4 shadow-sm", you ? "bg-primary/5" : "bg-card")}>
      <header className="mb-1 flex items-center justify-between text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5 font-medium text-foreground">
          {you ? <User className="size-3.5" aria-hidden /> : <Bot className="size-3.5" aria-hidden />}
          {you ? "You" : "Advisor"}
        </span>
        <LocalTime value={item.ts} />
      </header>
      <p className="whitespace-pre-wrap break-words text-sm">{item.text}</p>
    </article>
  );
}

export function ToolCallCard({ item, withChat }: { item: ToolCallItem; withChat: boolean }) {
  const outcome = verdict(item);
  return (
    <article className={cn("rounded-2xl border border-l-4 border-border bg-card p-4 shadow-sm", STRIPE[outcome.tone])}>
      <header className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3 className="flex items-center gap-2 text-sm font-medium">
          <Wrench className="size-3.5 text-muted-foreground" aria-hidden />
          <span>
            {item.agent} <span className="text-muted-foreground">→</span>{" "}
            <span className="rounded-md bg-muted px-1.5 py-0.5 font-mono text-[0.8rem]">{item.tool}</span>
          </span>
        </h3>
        <Pill tone={outcome.tone}>{outcome.text}</Pill>
        <span className="ml-auto flex items-center gap-3 text-xs text-muted-foreground">
          {withChat && <ChatLink session={item.session_id} />}
          <LocalTime value={item.ts} />
        </span>
      </header>
      <StepBadges steps={item.steps} />
      {Object.keys(item.args).length > 0 && (
        <p className="mt-3 break-words text-xs text-muted-foreground">
          Arguments: <code className="font-mono">{argsLine(item.args)}</code>
        </p>
      )}
    </article>
  );
}

export function ApprovalCard({ item, withChat }: { item: ApprovalItem; withChat: boolean }) {
  const to = String(item.payload.to ?? "?");
  const subject = String(item.payload.subject ?? "");
  return (
    <article className={cn("rounded-2xl border border-l-4 border-dashed border-border bg-card p-4", STRIPE[APPROVAL_TONE[item.status]])}>
      <header className="mb-1 flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3 className="flex items-center gap-2 text-sm font-medium">
          <ShieldCheck className="size-3.5 text-muted-foreground" aria-hidden />
          <span>
            approval <span className="text-muted-foreground">→</span>{" "}
            <span className="rounded-md bg-muted px-1.5 py-0.5 font-mono text-[0.8rem]">{item.tool}</span>
          </span>
        </h3>
        <Pill tone={APPROVAL_TONE[item.status]}>{APPROVAL_TEXT[item.status]}</Pill>
        <span className="ml-auto flex items-center gap-3 text-xs text-muted-foreground">
          {withChat && <ChatLink session={item.trace_id} />}
          <LocalTime value={item.ts} />
        </span>
      </header>
      <p className="break-words text-sm text-muted-foreground">
        To {to}: {subject}
      </p>
    </article>
  );
}

export function TimelineRow({ item, withChat }: { item: TimelineItem; withChat: boolean }) {
  switch (item.kind) {
    case "message":
      return <MessageRow item={item} />;
    case "tool_call":
      return <ToolCallCard item={item} withChat={withChat} />;
    case "approval":
      return <ApprovalCard item={item} withChat={withChat} />;
  }
}
