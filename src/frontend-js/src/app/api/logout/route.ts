import { NextResponse } from "next/server";

import { checkStateChanging } from "@/lib/server/guard";
import { SESSION_COOKIE } from "@/lib/session";

export const dynamic = "force-dynamic";

/** Sign out: the cookie is cleared. (A stolen cookie stays valid until it expires: it is not tracked on the server.) */
export async function POST(request: Request) {
  const refusal = checkStateChanging(request.headers);
  if (!refusal.ok) return NextResponse.json({ error: refusal.message }, { status: refusal.status });
  const response = NextResponse.json({ ok: true });
  response.cookies.set(SESSION_COOKIE, "", { httpOnly: true, sameSite: "strict", path: "/", maxAge: 0 });
  return response;
}
