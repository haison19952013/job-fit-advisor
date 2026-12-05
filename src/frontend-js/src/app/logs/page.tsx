import { ScrollText } from "lucide-react";
import type { Metadata } from "next";

import { TimelineRow } from "@/components/logs/items";
import { LogFilters } from "@/components/logs/log-filters";
import { Notice } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/page-header";
import { ALL, parseLogParams } from "@/lib/logs";
import { RECENT_CALLS, type LogsView, loadLogsView } from "@/lib/server/logs-view";
import { explainFailure } from "@/lib/server/respond";

export const metadata: Metadata = { title: "Logs" };
export const dynamic = "force-dynamic"; // the log is read again on every visit

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

export default async function LogsPage({ searchParams }: Props) {
  const params = parseLogParams(await searchParams);
  let view: LogsView | undefined;
  let problem: string | undefined;
  try {
    view = await loadLogsView(params);
  } catch (error) {
    problem = explainFailure(error).message;
  }

  return (
    <section className="mx-auto max-w-4xl space-y-4">
      <PageHeader icon={ScrollText} title="Logs">
        What you and the agents said, what the tool harness decided on every tool call, and the approvals you were
        asked for, each in the chat it belongs to.
      </PageHeader>

      {!view ? (
        <Notice tone="error" title="The logs could not be loaded">
          {problem}
        </Notice>
      ) : (
        <>
          <LogFilters
            chats={view.offered.map((c) => ({ id: c.session_id, created: c.created, title: c.title }))}
            minutes={view.minutes}
            params={{ ...params, session: view.chat?.session_id ?? ALL }}
            user={view.user}
          />
          <p className="text-sm text-muted-foreground">
            {view.chat
              ? `Chat ${view.chat.session_id} with ${view.chat.agent}, oldest first.`
              : `All chats, newest first (the latest ${RECENT_CALLS} tool calls).`}
          </p>
          {view.truncated && <Notice>Only the newest tool calls of this chat are shown.</Notice>}
          {view.visible.length === 0 ? (
            <Notice>Nothing matches these filters.</Notice>
          ) : (
            <ol className="space-y-3">
              {view.visible.map((item, index) => (
                <li key={`${item.kind}-${item.ts}-${index}`}>
                  <TimelineRow item={item} withChat={!view.chat} />
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </section>
  );
}
