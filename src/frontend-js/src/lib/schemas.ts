import { z } from "zod";

/**
 * What the backend's read routes return (src/backend/api/logs.py, approvals.py, memory.py), as the
 * page needs it. tests/unit/schemas.test.ts checks every schema against answers captured from the
 * real backend (tests/fixtures/api/, written by tests/test_api_fixtures.py).
 *
 * zod objects drop fields they do not name, so what the page never shows (an approval's
 * `payload_hash` and `user_id`) never reaches it. Everything below is text we did not write (tool
 * names, arguments, chat messages, notes): the page renders it as text and never as markup.
 */

const isoTime = z.string().refine((value) => !Number.isNaN(Date.parse(value)), "not a time");

export const STEP_STATUSES = ["passed", "denied", "pending_approval", "not_reached", "error"] as const;
export const StepStatus = z.enum(STEP_STATUSES);
export type StepStatus = z.infer<typeof StepStatus>;

export const Step = z.object({
  step: z.string(),
  label: z.string(),
  status: StepStatus,
  detail: z.string(),
});
export type Step = z.infer<typeof Step>;

export const MessageItem = z.object({
  kind: z.literal("message"),
  ts: isoTime,
  role: z.enum(["user", "assistant"]),
  text: z.string(),
  // who said it, for an assistant message: the advisor or a sub-agent it called (absent in older answers)
  author: z.string().nullish(),
  // on the answer after a scoring turn: the report to fetch and the ranking rows to draw again
  report_id: z.string().nullish(),
  ranking: z.array(z.unknown()).nullish(),
  // on the answer after an approved send: what the send returned ({ sent, to } or { error })
  send: z.record(z.string(), z.unknown()).nullish(),
});
export type MessageItem = z.infer<typeof MessageItem>;

export const ToolCallItem = z.object({
  kind: z.literal("tool_call"),
  ts: isoTime,
  session_id: z.string().nullable(), // the chat it ran in (null for older rows)
  agent: z.string(),
  tool: z.string(),
  args: z.record(z.string(), z.unknown()),
  decision: z.enum(["allow", "deny"]),
  code: z.string().nullable(),
  result: z.string().nullable(),
  latency_ms: z.number().nullable(),
  steps: z.array(Step),
});
export type ToolCallItem = z.infer<typeof ToolCallItem>;

export const APPROVAL_STATUSES = ["pending", "used", "rejected", "expired"] as const;
export const ApprovalStatus = z.enum(APPROVAL_STATUSES);
export type ApprovalStatus = z.infer<typeof ApprovalStatus>;

export const ApprovalItem = z.object({
  kind: z.literal("approval"),
  ts: isoTime, // when it was asked
  id: z.string(),
  tool: z.string(),
  status: ApprovalStatus,
  payload: z.record(z.string(), z.unknown()),
  trace_id: z.string().nullable(), // the chat it was asked in
  created_at: isoTime,
  expires_at: isoTime,
  decided_at: isoTime.nullable(),
});
export type ApprovalItem = z.infer<typeof ApprovalItem>;

export const TimelineItem = z.discriminatedUnion("kind", [MessageItem, ToolCallItem, ApprovalItem]);
export type TimelineItem = z.infer<typeof TimelineItem>;

export const ChatSummary = z.object({
  session_id: z.string(),
  user: z.string(),
  agent: z.string(),
  created: isoTime,
  last_update: isoTime,
  title: z.string(),
});
export type ChatSummary = z.infer<typeof ChatSummary>;

export const ChatLog = z.object({
  session_id: z.string(),
  user: z.string(),
  agent: z.string(),
  timeline: z.array(TimelineItem),
  truncated: z.boolean(),
});
export type ChatLog = z.infer<typeof ChatLog>;

export const Note = z.object({
  id: z.string(),
  kind: z.string(),
  note: z.string(),
  created_at: z.number(), // seconds since 1970
});
export type Note = z.infer<typeof Note>;

export const ChatList = z.array(ChatSummary);
export const ToolCallList = z.array(ToolCallItem);
export const ApprovalList = z.array(ApprovalItem);
export const NoteList = z.array(Note);

/** The chat's latest turn (`GET /ai/sessions/{id}`): whether it is still running and the ADK events so far. */
export const LastTurn = z.object({
  running: z.boolean(),
  events: z.array(z.record(z.string(), z.unknown())),
});
export type LastTurn = z.infer<typeof LastTurn>;

/** One row of `score_jobs.ranking` (src/backend/tools/chat_tools.py): the job, its score and its bucket. */
export const RankingRow = z.object({
  job: z.string(),
  overall: z.number(),
  bucket: z.string(),
  // the dimensions the overall is made of; null when the posting does not ask for one, absent in older answers
  skills: z.number().nullish(),
  experience: z.number().nullish(),
  education: z.number().nullish(),
});
export type RankingRow = z.infer<typeof RankingRow>;
export const Ranking = z.array(RankingRow);

/** A next-step button the advisor offered. `query` is what a click sends, word for word. */
export const Suggestion = z.object({ label: z.string(), query: z.string() });
export type Suggestion = z.infer<typeof Suggestion>;
export const Suggestions = z.array(Suggestion);

/**
 * What an approval request would send, as the card shows it. Only these three strings: anything else in the
 * payload stays on the server. A payload without a `to` and a `subject` is not a draft the card can show.
 */
export const ApprovalDraft = z.object({
  to: z.string(),
  subject: z.string(),
  body: z.string().default(""),
});
export type ApprovalDraft = z.infer<typeof ApprovalDraft>;

/** The answer of `GET /api/approvals/[id]`: one approval, reduced to what the card needs. */
export const ApprovalView = z.object({
  status: ApprovalStatus,
  expires_at: isoTime,
  draft: ApprovalDraft.nullable(),
});
export type ApprovalView = z.infer<typeof ApprovalView>;
