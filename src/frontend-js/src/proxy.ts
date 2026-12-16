import { type NextRequest, NextResponse } from "next/server";

import { type FrontendConfig, ConfigError, parseConfig } from "@/lib/server/config";
import { isAllowedHost } from "@/lib/server/guard";
import { SESSION_COOKIE, verifySession } from "@/lib/session";

/**
 * Runs before every page and route (Next 16 calls this file `proxy`; it was `middleware`):
 *  - refuses a Host header that is not this machine or a configured public host (DNS rebinding),
 *  - in login mode, lets only the sign-in page and route through without a valid session: pages
 *    redirect to /login, API calls get 401,
 *  - sets a Content-Security-Policy with a fresh nonce for the page's own scripts.
 */

// Reachable without signing in: the form, the sign-in call, the launcher's health probe, and the tab icon
// (a static picture; the browser asks for it on the sign-in page too).
const OPEN_PATHS = new Set(["/login", "/api/login", "/api/health", "/icon.svg"]);

let cached: FrontendConfig | undefined;
function loadConfig(): FrontendConfig | undefined {
  try {
    cached ??= parseConfig(process.env);
    return cached;
  } catch (error) {
    if (error instanceof ConfigError) {
      console.error("frontend server is not set up:", error.message);
      return undefined;
    }
    throw error;
  }
}

export async function proxy(request: NextRequest) {
  const cfg = loadConfig();
  // Misconfigured: fail closed (the route handlers would report the missing setting, but a page must not render).
  if (!cfg) return new NextResponse("The frontend server is not set up. See its log.", { status: 500 });
  if (!isAllowedHost(request.headers.get("host"), cfg.publicHosts)) {
    return new NextResponse("Unknown host", { status: 403 });
  }

  const { pathname } = request.nextUrl;
  if (cfg.login && !OPEN_PATHS.has(pathname)) {
    const user = await verifySession(
      request.cookies.get(SESSION_COOKIE)?.value,
      cfg.login.sessionSecret,
      Math.floor(Date.now() / 1000),
    );
    if (!user) {
      if (pathname.startsWith("/api/")) {
        return NextResponse.json({ error: "Please sign in." }, { status: 401 });
      }
      const login = new URL("/login", request.url);
      if (pathname !== "/") login.searchParams.set("next", pathname + request.nextUrl.search);
      return NextResponse.redirect(login);
    }
  }

  const nonce = btoa(crypto.randomUUID());
  const dev = process.env.NODE_ENV !== "production";
  const csp = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "frame-ancestors 'none'",
    "form-action 'self'",
    "base-uri 'none'",
    "object-src 'none'",
  ].join("; ");

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("content-security-policy", csp);
  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("content-security-policy", csp);
  response.headers.set("cache-control", "no-store");
  return response;
}

export const config = {
  matcher: [{ source: "/((?!_next/static|_next/image|favicon.ico).*)" }],
};
