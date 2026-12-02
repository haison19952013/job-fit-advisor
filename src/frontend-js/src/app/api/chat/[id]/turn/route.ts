import { NextResponse } from "next/server";

import { CHAT_AGENT } from "@/lib/server/api";
import { backendFetch, config } from "@/lib/server/backend";
import { MESSAGE_MAX_CHARS } from "@/lib/chat/limits";
import { checkStateChanging, isSessionId, publicStatus, userMessage } from "@/lib/server/guard";
import { failure } from "@/lib/server/respond";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";

/**
 * Send one message and stream the advisor's events back as the backend sends them. The browser's
 * body is `{ message }` and nothing else: the agent and the chat id are set here, so this route can
 * only talk to the advisor in a chat id that looks like one.
 */
export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const refusal = checkStateChanging(request.headers);
  if (!refusal.ok) return NextResponse.json({ error: refusal.message }, { status: refusal.status });

  const { id } = await params;
  if (!isSessionId(id)) return NextResponse.json({ error: userMessage(404) }, { status: 404 });

  let message: unknown;
  try {
    const body: unknown = await request.json();
    message = typeof body === "object" && body !== null && "message" in body ? body.message : undefined;
  } catch {
    message = undefined;
  }
  if (typeof message !== "string" || message.length === 0 || message.length > MESSAGE_MAX_CHARS) {
    return NextResponse.json({ error: userMessage(422) }, { status: 422 });
  }

  try {
    const upstream = await backendFetch("/ai/run/stream", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ agent: CHAT_AGENT, session_id: id, message }),
      // leaving the page ends this read; the backend finishes the turn on its own
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(config().requestTimeoutMs)]),
    });
    if (!upstream.ok || !upstream.body) {
      const status = upstream.status;
      return NextResponse.json({ error: userMessage(status) }, { status: publicStatus(status) });
    }
    return new Response(upstream.body, {
      headers: { "content-type": "text/event-stream", "cache-control": "no-cache, no-transform" },
    });
  } catch (error) {
    return failure(error);
  }
}
