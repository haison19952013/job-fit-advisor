/**
 * What the frontend server needs from its environment. There are no defaults (the repo rule:
 * `settings.json` is the source of truth and the launcher hands the values over), so a missing or
 * unsafe value stops the first request with a message that names it. Pure on purpose: the keys are
 * parameters here, and only `backend.ts` (marked server-only) reads them from the environment.
 *
 * Two ways to run:
 *  - single user (local): `USER_API_KEY` is the one user's key, no login;
 *  - login: `WEB_USERS_FILE` names the file of users (password hash and API key each) and
 *    `SESSION_SECRET` signs the session cookie; the server then calls the backend with the key of
 *    whoever is signed in. `PUBLIC_HOSTS` (host names a tunnel serves this app under) is accepted
 *    only in this mode, so a public address never reaches an app without a login.
 */

export type FrontendConfig = {
  backendUrl: string;
  /** The single user's key; absent in login mode. */
  apiKey?: string;
  /** Login mode: the users file and the cookie-signing secret. */
  login?: { usersFile: string; sessionSecret: string };
  publicHosts: string[];
  requestTimeoutMs: number;
  maxUploadBytes: number;
};

export class ConfigError extends Error {}

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]"]);
const HOST_NAME = /^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$/;

type Env = Record<string, string | undefined>;

function required(env: Env, name: string): string {
  const value = env[name];
  if (!value) throw new ConfigError(`${name} is not set (the launcher passes it from settings.json and .env)`);
  return value;
}

function positiveInt(env: Env, name: string): number {
  const text = required(env, name);
  const value = Number(text);
  if (!Number.isInteger(value) || value <= 0) throw new ConfigError(`${name} must be a positive whole number`);
  return value;
}

/** `PUBLIC_HOSTS`: comma-separated host names (no port, no scheme); anything else stops start-up. */
function publicHosts(env: Env): string[] {
  const hosts = (env.PUBLIC_HOSTS ?? "")
    .split(",")
    .map((h) => h.trim().toLowerCase())
    .filter(Boolean);
  for (const host of hosts) {
    if (!HOST_NAME.test(host)) throw new ConfigError("PUBLIC_HOSTS must list plain host names such as app.example.com");
  }
  return hosts;
}

export function parseConfig(env: Env): FrontendConfig {
  const backendUrl = required(env, "BACKEND_URL");
  let url: URL;
  try {
    url = new URL(backendUrl);
  } catch {
    throw new ConfigError("BACKEND_URL is not a valid URL");
  }
  // The server adds an API key to every call it makes, so it may only call the local backend.
  if (url.protocol !== "http:" || !LOOPBACK_HOSTS.has(url.hostname)) {
    throw new ConfigError("BACKEND_URL must be http on 127.0.0.1 or localhost");
  }
  const common = {
    backendUrl: url.origin,
    publicHosts: publicHosts(env),
    requestTimeoutMs: positiveInt(env, "REQUEST_TIMEOUT_S") * 1000,
    maxUploadBytes: positiveInt(env, "MAX_UPLOAD_BYTES"),
  };
  if (env.WEB_USERS_FILE) {
    const sessionSecret = required(env, "SESSION_SECRET");
    if (sessionSecret.length < 32) throw new ConfigError("SESSION_SECRET must be at least 32 characters");
    return { ...common, login: { usersFile: env.WEB_USERS_FILE, sessionSecret } };
  }
  if (common.publicHosts.length > 0) {
    throw new ConfigError("PUBLIC_HOSTS needs a login: set WEB_USERS_FILE (a public address must not open a single-user app)");
  }
  return { ...common, apiKey: required(env, "USER_API_KEY") };
}
