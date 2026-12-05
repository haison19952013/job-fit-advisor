import { NextResponse } from "next/server";

import { config } from "@/lib/server/backend";
import { ConfigError } from "@/lib/server/config";
import { checkStateChanging } from "@/lib/server/guard";
import { loginThrottle } from "@/lib/server/throttle";
import { checkPassword, loadUsers } from "@/lib/server/web-users";
import { SESSION_COOKIE, SESSION_TTL_S, USERNAME, signSession } from "@/lib/session";

export const dynamic = "force-dynamic";

const MAX_PASSWORD_CHARS = 200;
const WRONG = "Wrong user name or password.";

/**
 * Sign in: a user name and a password, checked against the users file. The answer is the same fixed
 * sentence for an unknown name and a wrong password. On success the browser gets the signed session
 * cookie (HttpOnly, SameSite=Strict, Secure when the page came over https) and nothing else: no key.
 */
export async function POST(request: Request) {
  const refusal = checkStateChanging(request.headers);
  if (!refusal.ok) return NextResponse.json({ error: refusal.message }, { status: refusal.status });

  let cfg;
  try {
    cfg = config();
  } catch (error) {
    if (error instanceof ConfigError) console.error("frontend server is not set up:", error.message);
    return NextResponse.json({ error: "The frontend server is not set up. See its log." }, { status: 500 });
  }
  if (!cfg.login) return NextResponse.json({ error: "Not found." }, { status: 404 });

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: WRONG }, { status: 400 });
  }
  const { username, password } = (body ?? {}) as Record<string, unknown>;
  if (
    typeof username !== "string" ||
    typeof password !== "string" ||
    !USERNAME.test(username) ||
    password.length === 0 ||
    password.length > MAX_PASSWORD_CHARS
  ) {
    return NextResponse.json({ error: WRONG }, { status: 400 });
  }

  const nowS = Math.floor(Date.now() / 1000);
  if (loginThrottle.blocked(username, nowS)) {
    return NextResponse.json({ error: "Too many attempts. Wait a few minutes and try again." }, { status: 429 });
  }
  let ok = false;
  try {
    ok = await checkPassword(loadUsers(cfg.login.usersFile), username, password);
  } catch (error) {
    if (error instanceof ConfigError) console.error("frontend server is not set up:", error.message);
    return NextResponse.json({ error: "The frontend server is not set up. See its log." }, { status: 500 });
  }
  if (!ok) {
    loginThrottle.failed(username, nowS);
    return NextResponse.json({ error: WRONG }, { status: 401 });
  }
  loginThrottle.succeeded(username);

  const response = NextResponse.json({ ok: true });
  response.cookies.set(SESSION_COOKIE, await signSession(username, cfg.login.sessionSecret, nowS), {
    httpOnly: true,
    sameSite: "strict",
    secure: request.headers.get("x-forwarded-proto") === "https" || new URL(request.url).protocol === "https:",
    path: "/",
    maxAge: SESSION_TTL_S,
  });
  return response;
}
