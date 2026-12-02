import { NextResponse } from "next/server";

import { BackendError } from "@/lib/server/api";
import { backendFetch } from "@/lib/server/backend";
import { isReportId, userMessage } from "@/lib/server/guard";
import { failure } from "@/lib/server/respond";

export const dynamic = "force-dynamic";

/** A fit report's markdown. Sent as plain text: the page decides how to draw it (safely). */
export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!isReportId(id)) return NextResponse.json({ error: userMessage(404) }, { status: 404 });
  try {
    const response = await backendFetch(`/reports/${id}`);
    if (!response.ok) throw new BackendError(response.status);
    return new Response(await response.text(), { headers: { "content-type": "text/plain; charset=utf-8" } });
  } catch (error) {
    return failure(error);
  }
}
