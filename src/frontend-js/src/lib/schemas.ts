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
