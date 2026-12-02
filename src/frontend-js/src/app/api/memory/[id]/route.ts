import { NextResponse } from "next/server";

import { BackendError } from "@/lib/server/api";
import { backendFetch } from "@/lib/server/backend";
import { checkStateChanging, isNoteId, userMessage } from "@/lib/server/guard";
import { failure } from "@/lib/server/respond";

export const dynamic = "force-dynamic";

/**
 * Delete one long-term note. The Memory page is the only place that deletes (the advisor has no
 * delete tool), so this route does one thing: the same call, for a note id that looks like one, from
 * this app's own page.
 */
export async function DELETE(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const refusal = checkStateChanging(request.headers);
  if (!refusal.ok) return NextResponse.json({ error: refusal.message }, { status: refusal.status });

  const { id } = await params;
  if (!isNoteId(id)) return NextResponse.json({ error: userMessage(404) }, { status: 404 });

  try {
    const response = await backendFetch(`/memory/${id}`, { method: "DELETE" });
    if (!response.ok) throw new BackendError(response.status);
    return NextResponse.json({ deleted: id });
  } catch (error) {
    return failure(error);
  }
}
