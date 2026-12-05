import "server-only";

import { cookies } from "next/headers";

import { SESSION_COOKIE, verifySession } from "@/lib/session";

import { type FrontendConfig, ConfigError, parseConfig } from "./config";
import { loadUsers } from "./web-users";

/**
 * The only module that reads API keys, and the only place that calls the backend. It is marked
 * server-only, so a client component that imports it fails the build instead of shipping a key.
 * Route handlers pass a fixed path (never a path taken from the browser).
 *
 * Whose key: in login mode the key of the user in the signed session cookie (looked up in the users
 * file, never taken from the request); otherwise the single user's `USER_API_KEY`.
 */

let cached: FrontendConfig | undefined;

export function config(): FrontendConfig {
  cached ??= parseConfig(process.env);
  return cached;
}

/** Nobody is signed in (the proxy normally stops such a request first). */
export class NotSignedIn extends Error {}

/** The signed-in user's name, or null (single-user mode has no names). */
export async function currentUser(): Promise<string | null> {
  const { login } = config();
  if (!login) return null;
  const store = await cookies();
  return verifySession(store.get(SESSION_COOKIE)?.value, login.sessionSecret, Math.floor(Date.now() / 1000));
}

async function apiKeyForRequest(): Promise<string> {
  const { apiKey, login } = config();
  if (!login) {
    if (!apiKey) throw new ConfigError("USER_API_KEY is not set");
    return apiKey;
  }
  const username = await currentUser();
  const user = username ? loadUsers(login.usersFile).get(username) : undefined;
  if (!user) throw new NotSignedIn("no signed-in user");
  return user.api_key;
}

export async function backendFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const { backendUrl, requestTimeoutMs } = config();
  const headers = new Headers(init.headers);
  headers.set("X-API-Key", await apiKeyForRequest());
  return fetch(`${backendUrl}${path}`, {
    ...init,
    headers,
    cache: "no-store",
    signal: init.signal ?? AbortSignal.timeout(requestTimeoutMs),
  });
}

/** A backend route that needs no key (`/healthz`): sent without one, so it works before anyone signs in. */
export async function backendPublicFetch(path: string): Promise<Response> {
  const { backendUrl, requestTimeoutMs } = config();
  return fetch(`${backendUrl}${path}`, { cache: "no-store", signal: AbortSignal.timeout(requestTimeoutMs) });
}
