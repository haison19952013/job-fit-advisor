import { NextResponse } from "next/server";

import { ApprovalDraft, type ApprovalView } from "@/lib/schemas";
import { listApprovals } from "@/lib/server/api";
import { isCallId, userMessage } from "@/lib/server/guard";
import { failure } from "@/lib/server/respond";

export const dynamic = "force-dynamic";

/**
 * The approval the advisor is waiting on: what would be sent, whether it is still pending and when it
 * expires. The backend has no route for one approval, so this reads the user's list and answers with the
 * match only, cut down to the draft's three strings (never the hash, the user id or other approvals).
 */
export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!isCallId(id)) return NextResponse.json({ error: userMessage(404) }, { status: 404 });
  try {
    const found = (await listApprovals()).find((approval) => approval.id === id);
    if (!found) return NextResponse.json({ error: userMessage(404) }, { status: 404 });
    const draft = ApprovalDraft.safeParse(found.payload);
    const view: ApprovalView = {
      status: found.status,
      expires_at: found.expires_at,
      draft: draft.success ? draft.data : null,
    };
    return NextResponse.json(view);
  } catch (error) {
    return failure(error);
  }
}
