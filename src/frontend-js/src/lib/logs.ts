import type { ApprovalItem, ApprovalStatus, TimelineItem, ToolCallItem } from "./schemas";

/**
 * How the Logs page reads the backend's records. A port of src/frontend/logview.py (what counts as a
 * problem, the verdict of a call, the approval wording) and of the filters in pages/2_Logs.py. The
 * backend decides what each step's status is (src/backend/harness/trace.py); this only chooses words.
 */

export type Tone = "ok" | "warn" | "danger" | "muted";

/** A call the harness refused or paused, whose tool failed, or an approval that was not used. */
export function isProblem(item: TimelineItem): boolean {
  if (item.kind === "approval") return item.status === "rejected" || item.status === "expired";
  if (item.kind === "tool_call") return item.decision === "deny" || (item.result !== null && item.result !== "ok");
  return false;
}

export type Verdict = { text: string; tone: Tone };

export function verdict(call: ToolCallItem): Verdict {
  const stopped = call.steps.find((step) => step.status === "denied" || step.status === "pending_approval");
  if (stopped?.status === "pending_approval") return { text: "waiting for your approval", tone: "warn" };
  if (stopped) return { text: `refused at ${stopped.label.toLowerCase()}`, tone: "danger" };
  if (call.result !== null && call.result !== "ok") return { text: "allowed, but the tool failed", tone: "danger" };
  return { text: "allowed", tone: "ok" };
}

export const APPROVAL_TONE: Record<ApprovalStatus, Tone> = {
  pending: "warn",
  used: "ok",
  rejected: "danger",
  expired: "muted",
};

export const APPROVAL_TEXT: Record<ApprovalStatus, string> = {
  pending: "waiting for your answer",
  used: "approved and used",
  rejected: "you said no",
  expired: "ran out of time",
};

const MAX_ARGS_CHARS = 200;

/** The arguments of a call as one short line (they were already redacted when the log was written). */
export function argsLine(args: Record<string, unknown>): string {
  return JSON.stringify(args).slice(0, MAX_ARGS_CHARS);
}

/** The minute an ISO time falls in, as an ISO time (UTC). What the "Created from" filter compares. */
export function floorMinute(ts: string): string {
  const time = new Date(ts);
  time.setUTCSeconds(0, 0);
  return time.toISOString();
}

export type LogFilter = {
  /** keep only items from this minute on (an ISO time from `floorMinute`) */
  from?: string;
  /** keep only refused, paused or failed calls and unused approvals */
  problems: boolean;
};

export function applyFilters(items: TimelineItem[], filter: LogFilter): TimelineItem[] {
  return items.filter((item) => {
    if (filter.from !== undefined && floorMinute(item.ts) < filter.from) return false;
    if (filter.problems && !isProblem(item)) return false; // messages are not problems
    return true;
  });
}

/** The minutes that have records, newest first: what the "Created from" menu offers. */
export function minutesOf(items: TimelineItem[]): string[] {
  return [...new Set(items.map((item) => floorMinute(item.ts)))].sort().reverse();
}

/** The chats that have an approval asked in them. */
export function chatsWithApproval(approvals: ApprovalItem[]): Set<string> {
  return new Set(approvals.flatMap((approval) => (approval.trace_id ? [approval.trace_id] : [])));
}

/** "All chats": the latest tool calls and every approval, newest first. */
export function mixedView(calls: ToolCallItem[], approvals: ApprovalItem[]): TimelineItem[] {
  return [...calls, ...approvals].sort((a, b) => Date.parse(b.ts) - Date.parse(a.ts));
}

export type LogParams = {
  session: string; // a chat id, or ALL
  from: string | undefined;
  problems: boolean;
  approvals: boolean;
};

export const ALL = "all";

type RawParams = Record<string, string | string[] | undefined>;

const first = (value: string | string[] | undefined): string | undefined => (Array.isArray(value) ? value[0] : value);

/** The page's filters from the address: anything unusable falls back to "no filter". */
export function parseLogParams(raw: RawParams): LogParams {
  const from = first(raw.from);
  const validFrom = from !== undefined && !Number.isNaN(Date.parse(from)) ? floorMinute(from) : undefined;
  return {
    session: first(raw.session) || ALL,
    from: validFrom,
    problems: first(raw.problems) === "1",
    approvals: first(raw.approvals) === "1",
  };
}

/** The address for a set of filters (only what differs from the default is written). */
export function logHref(params: LogParams): string {
  const query = new URLSearchParams();
  if (params.session !== ALL) query.set("session", params.session);
  if (params.from !== undefined) query.set("from", params.from);
  if (params.problems) query.set("problems", "1");
  if (params.approvals) query.set("approvals", "1");
  const text = query.toString();
  return text ? `/logs?${text}` : "/logs";
}
