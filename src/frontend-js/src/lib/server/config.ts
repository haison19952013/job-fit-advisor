/**
 * What the frontend server needs from its environment. There are no defaults (the repo rule:
 * `settings.json` is the source of truth and the launcher hands the values over), so a missing or
 * unsafe value stops the first request with a message that names it. Pure on purpose: the key is a
 * parameter here, and only `backend.ts` (marked server-only) reads it from the environment.
 */

export type FrontendConfig = {
  backendUrl: string;
  apiKey: string;
  requestTimeoutMs: number;
  maxUploadBytes: number;
};

export class ConfigError extends Error {}

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]"]);

function required(env: Record<string, string | undefined>, name: string): string {
  const value = env[name];
  if (!value) throw new ConfigError(`${name} is not set (the launcher passes it from settings.json and .env)`);
  return value;
}

function positiveInt(env: Record<string, string | undefined>, name: string): number {
  const text = required(env, name);
  const value = Number(text);
  if (!Number.isInteger(value) || value <= 0) throw new ConfigError(`${name} must be a positive whole number`);
  return value;
}

export function parseConfig(env: Record<string, string | undefined>): FrontendConfig {
  const backendUrl = required(env, "BACKEND_URL");
  let url: URL;
  try {
    url = new URL(backendUrl);
  } catch {
    throw new ConfigError("BACKEND_URL is not a valid URL");
  }
  // The server adds the API key to every call it makes, so it may only call the local backend.
  if (url.protocol !== "http:" || !LOOPBACK_HOSTS.has(url.hostname)) {
    throw new ConfigError("BACKEND_URL must be http on 127.0.0.1 or localhost");
  }
  return {
    backendUrl: url.origin,
    apiKey: required(env, "USER_API_KEY"),
    requestTimeoutMs: positiveInt(env, "REQUEST_TIMEOUT_S") * 1000,
    maxUploadBytes: positiveInt(env, "MAX_UPLOAD_BYTES"),
  };
}
