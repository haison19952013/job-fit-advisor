import { NextResponse } from "next/server";

import { lastTurn } from "@/lib/server/api";
import { isSessionId, userMessage } from "@/lib/server/guard";
import { failure } from "@/lib/server/respond";

export const dynamic = "force-dynamic";

/** The chat's latest turn so far, for a page that was left while the advisor worked. */
export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!isSessionId(id)) return NextResponse.json({ error: userMessage(404) }, { status: 404 });
  try {
    return NextResponse.json(await lastTurn(id));
  } catch (error) {
    return failure(error);
  }
}
