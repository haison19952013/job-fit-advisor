/**
 * The signed session cookie: `<username>.<expiry seconds>.<signature>`, signed with HMAC-SHA256 under
 * SESSION_SECRET. Web Crypto only, so the same code runs in `proxy.ts` and in route handlers. Holds no
 * key and no password; the user's API key stays in the users file on the server.
 */

export const SESSION_COOKIE = "fitwise_session";
export const SESSION_TTL_S = 8 * 3600;

const encoder = new TextEncoder();

async function hmacKey(secret: string): Promise<CryptoKey> {
  return crypto.subtle.importKey("raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, [
    "sign",
    "verify",
  ]);
}

function toHex(bytes: ArrayBuffer): string {
  return [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function fromHex(text: string): Uint8Array<ArrayBuffer> | null {
  if (!/^[0-9a-f]+$/.test(text) || text.length % 2 !== 0) return null;
  const bytes = new Uint8Array(new ArrayBuffer(text.length / 2));
  for (let i = 0; i < bytes.length; i++) bytes[i] = Number.parseInt(text.slice(i * 2, i * 2 + 2), 16);
  return bytes;
}

/** A user name that may go in a cookie and a file key (what add_user.py accepts). */
export const USERNAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;

export async function signSession(username: string, secret: string, nowS: number, ttlS = SESSION_TTL_S): Promise<string> {
  if (!USERNAME.test(username)) throw new Error("invalid user name");
  const payload = `${username}.${nowS + ttlS}`;
  const signature = await crypto.subtle.sign("HMAC", await hmacKey(secret), encoder.encode(payload));
  return `${payload}.${toHex(signature)}`;
}

/** The signed-in user name, or null for anything missing, malformed, tampered with or expired. */
export async function verifySession(value: string | undefined, secret: string, nowS: number): Promise<string | null> {
  if (!value) return null;
  const parts = value.split(".");
  // the user name may itself contain dots: the last two parts are expiry and signature
  const signature = parts.pop();
  const expiry = parts.pop();
  const username = parts.join(".");
  if (!signature || !expiry || !USERNAME.test(username) || !/^\d{1,12}$/.test(expiry)) return null;
  const bytes = fromHex(signature);
  if (!bytes) return null;
  const ok = await crypto.subtle.verify("HMAC", await hmacKey(secret), bytes, encoder.encode(`${username}.${expiry}`));
  return ok && Number(expiry) > nowS ? username : null;
}
