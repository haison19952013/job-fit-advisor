import { NextResponse } from "next/server";

import { type AdkEvent, lastText, sendOutcome } from "@/lib/events";
import { BackendError, CHAT_AGENT } from "@/lib/server/api";
import { backendFetch } from "@/lib/server/backend";
import { checkStateChanging, isCallId, isSessionId, userMessage } from "@/lib/server/guard";
import { failure } from "@/lib/server/respond";

export const dynamic = "force-dynamic";

/**
 * The user's yes or no to the approval request their chat is paused on. The body is `{ call_id, confirmed }`
 * and nothing else; the agent is set here. Whether a send really happens is still decided by the backend (an
 * approval row bound to the exact content), not by this answer. Only the advisor's last words and what the
 * send itself returned (sent, or why not) come back.
 */
export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const refusal = checkStateChanging(request.headers);
  if (!refusal.ok) return NextResponse.json({ error: refusal.message }, { status: refusal.status });

  const { id } = await params;
  if (!isSessionId(id)) return NextResponse.json({ error: userMessage(404) }, { status: 404 });

  let callId: unknown;
  let confirmed: unknown;
  try {
    const body = (await request.json()) as Record<string, unknown>;
    ({ call_id: callId, confirmed } = body);
  } catch {
    callId = confirmed = undefined;
  }
  if (typeof callId !== "string" || !isCallId(callId) || typeof confirmed !== "boolean") {
    return NextResponse.json({ error: userMessage(422) }, { status: 422 });
  }

  try {
    // never retried here: a second answer would be a second decision
    const response = await backendFetch("/ai/confirm", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ agent: CHAT_AGENT, session_id: id, call_id: callId, confirmed }),
    });
    if (!response.ok) throw new BackendError(response.status);
    const events: unknown = await response.json();
    if (!Array.isArray(events)) throw new BackendError(502);
    return NextResponse.json({ text: lastText(events as AdkEvent[]), send: sendOutcome(events as AdkEvent[]) });
  } catch (error) {
    return failure(error);
  }
}
