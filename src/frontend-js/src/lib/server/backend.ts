import "server-only";

import { type FrontendConfig, parseConfig } from "./config";

/**
 * The only module that reads USER_API_KEY, and the only place that calls the backend. It is marked
 * server-only, so a client component that imports it fails the build instead of shipping the key.
 * Route handlers pass a fixed path (never a path taken from the browser).
 */

let cached: FrontendConfig | undefined;

export function config(): FrontendConfig {
  cached ??= parseConfig(process.env);
  return cached;
}

export async function backendFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const { backendUrl, apiKey, requestTimeoutMs } = config();
  const headers = new Headers(init.headers);
  headers.set("X-API-Key", apiKey);
  return fetch(`${backendUrl}${path}`, {
    ...init,
    headers,
    cache: "no-store",
    signal: init.signal ?? AbortSignal.timeout(requestTimeoutMs),
  });
}
