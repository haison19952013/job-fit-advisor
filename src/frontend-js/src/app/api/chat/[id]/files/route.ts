import { NextResponse } from "next/server";

import { BackendError } from "@/lib/server/api";
import { backendFetch, config } from "@/lib/server/backend";
import { checkStateChanging, isSessionId, uploadProblem, userMessage } from "@/lib/server/guard";
import { failure } from "@/lib/server/respond";

export const dynamic = "force-dynamic";

/**
 * Attach a CV or a job description to this chat. The size and type are checked here so a refused file
 * is not uploaded for nothing; the backend checks again and stays the authority.
 */
export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const refusal = checkStateChanging(request.headers);
  if (!refusal.ok) return NextResponse.json({ error: refusal.message }, { status: refusal.status });

  const { id } = await params;
  const kind = new URL(request.url).searchParams.get("kind");
  if (!isSessionId(id) || (kind !== "cv" && kind !== "jd")) {
    return NextResponse.json({ error: userMessage(404) }, { status: 404 });
  }

  try {
    const form = await request.formData();
    const file = form.get("file");
    if (!(file instanceof File)) return NextResponse.json({ error: userMessage(422) }, { status: 422 });
    const problem = uploadProblem(file.name, file.size, config().maxUploadBytes);
    if (problem) return NextResponse.json({ error: userMessage(problem) }, { status: problem });

    const forward = new FormData();
    forward.set("file", file, file.name);
    const response = await backendFetch(`/files?kind=${kind}&chat=${id}`, { method: "POST", body: forward });
    if (!response.ok) throw new BackendError(response.status);
    return NextResponse.json({ ok: true });
  } catch (error) {
    return failure(error);
  }
}
