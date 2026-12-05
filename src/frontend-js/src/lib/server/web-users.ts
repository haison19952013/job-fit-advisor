import "server-only";

import { readFileSync, statSync } from "node:fs";
import { randomBytes, scrypt, timingSafeEqual } from "node:crypto";

import { z } from "zod";

import { ConfigError } from "./config";

/**
 * The users who may sign in: `data/web_users.json`, written by `scripts/add_user.py --web-login`.
 *
 *   {"alice": {"password": "scrypt$16384$8$1$<salt hex>$<hash hex>", "api_key": "...", "name": "Alice"}}
 *
 * The password is only a hash. The API key is the user's own backend key (what the backend binds to one
 * user id and one list of scopes): it stays in this server and is added to that user's backend calls,
 * so the permissions of the signed-in user are exactly the backend's permissions for that key.
 * Re-read when the file changes; a missing or broken file means nobody can sign in.
 */

const SCRYPT_PREFIX = "scrypt";
const KEY_LENGTH = 32;

const UserRecord = z.object({
  password: z.string().regex(/^scrypt\$\d+\$\d+\$\d+\$[0-9a-f]+\$[0-9a-f]+$/),
  api_key: z.string().min(16),
  name: z.string().nullish(),
});
export type WebUser = z.infer<typeof UserRecord>;

let cache: { path: string; mtimeMs: number; users: Map<string, WebUser> } | undefined;

export function loadUsers(path: string): Map<string, WebUser> {
  let mtimeMs: number;
  try {
    mtimeMs = statSync(path).mtimeMs;
  } catch {
    throw new ConfigError("WEB_USERS_FILE cannot be read (create users with scripts/add_user.py --web-login)");
  }
  if (cache && cache.path === path && cache.mtimeMs === mtimeMs) return cache.users;
  let raw: unknown;
  try {
    raw = JSON.parse(readFileSync(path, "utf-8"));
  } catch {
    throw new ConfigError("WEB_USERS_FILE is not valid JSON");
  }
  const parsed = z.record(z.string(), UserRecord).safeParse(raw);
  if (!parsed.success) throw new ConfigError("WEB_USERS_FILE has an entry that is not {password, api_key, name}");
  const users = new Map(Object.entries(parsed.data));
  cache = { path, mtimeMs, users };
  return users;
}

function derive(password: string, salt: Buffer, n: number, r: number, p: number): Promise<Buffer> {
  return new Promise((resolve, reject) => {
    scrypt(password.normalize("NFKC"), salt, KEY_LENGTH, { N: n, r, p, maxmem: 128 * n * r * 2 }, (err, key) =>
      err ? reject(err) : resolve(key),
    );
  });
}

/** A hash in the stored format; used by tests (the real ones are made by add_user.py with the same parameters). */
export async function hashPassword(password: string): Promise<string> {
  const salt = randomBytes(16);
  const key = await derive(password, salt, 16384, 8, 1);
  return `${SCRYPT_PREFIX}$16384$8$1$${salt.toString("hex")}$${key.toString("hex")}`;
}

async function matches(password: string, stored: string): Promise<boolean> {
  const [prefix, n, r, p, saltHex, hashHex] = stored.split("$");
  if (prefix !== SCRYPT_PREFIX || !n || !r || !p || !saltHex || !hashHex) return false;
  const expected = Buffer.from(hashHex, "hex");
  const key = await derive(password, Buffer.from(saltHex, "hex"), Number(n), Number(r), Number(p));
  return key.length === expected.length && timingSafeEqual(key, expected);
}

// Checked when the user name is unknown, so an unknown name costs the same time as a wrong password.
const DUMMY = `${SCRYPT_PREFIX}$16384$8$1$${"00".repeat(16)}$${"00".repeat(KEY_LENGTH)}`;

/** True only for a known user with the right password. */
export async function checkPassword(users: Map<string, WebUser>, username: string, password: string): Promise<boolean> {
  const user = users.get(username);
  const ok = await matches(password, user?.password ?? DUMMY);
  return user !== undefined && ok;
}
