"use client";

import { useRouter } from "next/navigation";
import { useId, useTransition } from "react";

import { formatTime } from "@/lib/format";
import { ALL, type LogParams, logHref } from "@/lib/logs";

export type ChatOption = { id: string; created: string; title: string };

const FIELD =
  "h-9 w-full rounded-lg border border-input bg-background px-3 text-sm shadow-xs transition-colors hover:border-ring/60 disabled:cursor-not-allowed disabled:bg-muted disabled:opacity-70 focus-visible:border-ring focus-visible:outline-2 focus-visible:outline-ring";
const CHECK =
  "flex cursor-pointer items-center gap-2 rounded-full border border-border bg-background px-3 py-1.5 transition-colors hover:bg-muted has-[:checked]:border-primary/50 has-[:checked]:bg-primary/10";

/**
 * The filters of the Logs page. They live in the address (so a filtered view can be linked and the
 * back button works): changing one navigates, and the page is read again on the server. It is also a
 * plain GET form, so it works without script too.
 */
export function LogFilters({
  chats,
  minutes,
  params,
  user,
}: {
  chats: ChatOption[];
  minutes: string[];
  params: LogParams;
  user: string;
}) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const ids = { session: useId(), from: useId(), user: useId() };

  function go(next: Partial<LogParams>) {
    startTransition(() => router.replace(logHref({ ...params, ...next }), { scroll: false }));
  }

  return (
    <form
      method="get"
      action="/logs"
      className="space-y-4 rounded-2xl border border-border bg-card p-4 shadow-sm"
      aria-busy={pending}
      onSubmit={(event) => event.preventDefault()}
    >
      <div className="grid gap-4 md:grid-cols-[3fr_2fr_2fr]">
        <div>
          <label htmlFor={ids.session} className="mb-1 block text-xs font-medium text-muted-foreground">
            Session
          </label>
          <select
            id={ids.session}
            name="session"
            className={FIELD}
            value={params.session}
            onChange={(event) => go({ session: event.target.value })}
          >
            <option value={ALL}>All chats</option>
            {chats.map((chat) => (
              <option key={chat.id} value={chat.id}>
                {formatTime(chat.created, "day")} · {chat.title}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={ids.from} className="mb-1 block text-xs font-medium text-muted-foreground">
            Created from
          </label>
          <select
            id={ids.from}
            name="from"
            className={FIELD}
            value={params.from ?? ""}
            onChange={(event) => go({ from: event.target.value || undefined })}
          >
            <option value="">Any time</option>
            {minutes.map((minute) => (
              <option key={minute} value={minute}>
                {formatTime(minute, "minute")}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={ids.user} className="mb-1 block text-xs font-medium text-muted-foreground">
            User
          </label>
          <input id={ids.user} className={FIELD} value={user} disabled readOnly aria-describedby={`${ids.user}-help`} />
          <p id={`${ids.user}-help`} className="mt-1 text-xs text-muted-foreground">
            You only see your own records.
          </p>
        </div>
      </div>

      <div className="flex flex-wrap gap-2 text-sm">
        <label className={CHECK}>
          <input
            type="checkbox"
            name="problems"
            value="1"
            checked={params.problems}
            onChange={(event) => go({ problems: event.target.checked })}
            className="size-4 accent-[var(--primary)]"
          />
          Only refused, paused or failed calls (and unused approvals)
        </label>
        <label className={CHECK}>
          <input
            type="checkbox"
            name="approvals"
            value="1"
            checked={params.approvals}
            onChange={(event) => go({ approvals: event.target.checked })}
            className="size-4 accent-[var(--primary)]"
          />
          Only sessions with an approval
        </label>
      </div>
      <noscript>
        <button type="submit" className="rounded-lg border border-border px-3 py-1.5 text-sm">
          Apply
        </button>
      </noscript>
    </form>
  );
}
