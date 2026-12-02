import { NextResponse } from "next/server";

import { BackendError, CHAT_AGENT } from "@/lib/server/api";
import { backendFetch } from "@/lib/server/backend";
import { checkStateChanging } from "@/lib/server/guard";
import { failure } from "@/lib/server/respond";

export const dynamic = "force-dynamic";

/** Start a chat with the advisor. The body is fixed here; nothing from the browser reaches the backend. */
export async function POST(request: Request) {
  const refusal = checkStateChanging(request.headers);
  if (!refusal.ok) return NextResponse.json({ error: refusal.message }, { status: refusal.status });
  try {
    const response = await backendFetch("/ai/sessions", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ agent: CHAT_AGENT, state: {} }),
    });
    if (!response.ok) throw new BackendError(response.status);
    const body: unknown = await response.json();
    const id = typeof body === "object" && body !== null && "session_id" in body ? body.session_id : undefined;
    if (typeof id !== "string" || !/^[0-9a-f]{32}$/.test(id)) throw new BackendError(502);
    return NextResponse.json({ session_id: id });
  } catch (error) {
    return failure(error);
  }
}
