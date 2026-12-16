import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { NextRequest } from "next/server";
import { beforeAll, describe, expect, it, vi } from "vitest";

const SECRET = "s".repeat(40);
const dir = mkdtempSync(join(tmpdir(), "login-"));
const usersFile = join(dir, "web_users.json");

vi.mock("@/lib/server/backend", () => ({
  config: () => ({ backendUrl: "http://127.0.0.1:8000", login: { usersFile, sessionSecret: SECRET }, publicHosts: [] }),
}));

import { POST as login } from "@/app/api/login/route";
import { POST as logout } from "@/app/api/logout/route";
import { hashPassword } from "@/lib/server/web-users";
import { SESSION_COOKIE, signSession, verifySession } from "@/lib/session";

beforeAll(async () => {
  writeFileSync(
    usersFile,
    JSON.stringify({
      alice: { password: await hashPassword("alice-pass"), api_key: "A".repeat(20) },
      bob: { password: await hashPassword("bob-pass"), api_key: "B".repeat(20) },
    }),
  );
});

const own = {
  host: "127.0.0.1:8502",
  origin: "http://127.0.0.1:8502",
  "x-requested-with": "job-fit-web",
  "content-type": "application/json",
};
const send = (body: unknown, headers: Record<string, string> = own) =>
  new Request("http://127.0.0.1:8502/api/login", { method: "POST", headers, body: JSON.stringify(body) });

describe("POST /api/login", () => {
  it("sets a signed, HttpOnly, SameSite=Strict cookie for the right password, and returns no key", async () => {
    const response = await login(send({ username: "alice", password: "alice-pass" }));
    expect(response.status).toBe(200);
    const setCookie = response.headers.get("set-cookie") ?? "";
    expect(setCookie).toMatch(/HttpOnly/i);
    expect(setCookie).toMatch(/SameSite=strict/i);
    const value = new RegExp(`${SESSION_COOKIE}=([^;]+)`).exec(setCookie)?.[1];
    expect(await verifySession(value, SECRET, Math.floor(Date.now() / 1000))).toBe("alice");
    expect(await response.text()).not.toMatch(/A{20}|alice-pass/);
  });

  it("marks the cookie Secure behind an https tunnel", async () => {
    const response = await login(send({ username: "bob", password: "bob-pass" }, { ...own, "x-forwarded-proto": "https" }));
    expect(response.headers.get("set-cookie")).toMatch(/Secure/i);
  });

  it("gives the same answer for a wrong password and an unknown user", async () => {
    const wrong = await login(send({ username: "alice", password: "nope" }));
    const unknown = await login(send({ username: "mallory", password: "nope" }));
    expect(wrong.status).toBe(401);
    expect(unknown.status).toBe(401);
    expect(await wrong.json()).toEqual(await unknown.json());
    expect(wrong.headers.get("set-cookie")).toBeNull();
  });

  it("refuses a page from another site (CSRF) and a missing request header", async () => {
    const foreign = send({ username: "alice", password: "alice-pass" }, { ...own, origin: "http://evil.example" });
    expect((await login(foreign)).status).toBe(403);
    const noHeader: Record<string, string> = { ...own };
    delete noHeader["x-requested-with"];
    expect((await login(send({ username: "alice", password: "alice-pass" }, noHeader))).status).toBe(403);
  });

  it.each([{}, { username: "alice" }, { username: 5, password: "x" }, { username: "../x", password: "x" }, { username: "alice", password: "x".repeat(201) }])(
    "refuses a malformed body: %j",
    async (body) => {
      expect((await login(send(body))).status).toBe(400);
    },
  );

  it("stops guessing: a user name is locked after five wrong passwords", async () => {
    for (let i = 0; i < 5; i++) await login(send({ username: "mallory2", password: `guess${i}` }));
    expect((await login(send({ username: "mallory2", password: "guess6" }))).status).toBe(429);
  });
});

describe("POST /api/logout", () => {
  it("clears the cookie, and only for the app's own page", async () => {
    const ok = await logout(new Request("http://127.0.0.1:8502/api/logout", { method: "POST", headers: own }));
    expect(ok.headers.get("set-cookie")).toMatch(new RegExp(`${SESSION_COOKIE}=;`));
    const foreign = await logout(
      new Request("http://127.0.0.1:8502/api/logout", { method: "POST", headers: { ...own, origin: "http://evil.example" } }),
    );
    expect(foreign.status).toBe(403);
  });
});

describe("the proxy in login mode", () => {
  const PUBLIC = "app.trycloudflare.com";

  async function run(url: string, headers: Record<string, string> = {}, env: Record<string, string> = {}) {
    vi.resetModules();
    vi.stubEnv("BACKEND_URL", "http://127.0.0.1:8000");
    vi.stubEnv("REQUEST_TIMEOUT_S", "10");
    vi.stubEnv("MAX_UPLOAD_BYTES", "1000");
    vi.stubEnv("WEB_USERS_FILE", usersFile);
    vi.stubEnv("SESSION_SECRET", SECRET);
    vi.stubEnv("PUBLIC_HOSTS", PUBLIC);
    for (const [k, v] of Object.entries(env)) vi.stubEnv(k, v);
    const { proxy } = await import("@/proxy");
    return proxy(new NextRequest(url, { headers }));
  }
  const cookieFor = async (name: string) =>
    `${SESSION_COOKIE}=${await signSession(name, SECRET, Math.floor(Date.now() / 1000))}`;

  it("sends a page without a session to /login, and an API call gets 401", async () => {
    const page = await run(`https://${PUBLIC}/logs`, { host: PUBLIC });
    expect(page.status).toBe(307);
    expect(page.headers.get("location")).toBe(`https://${PUBLIC}/login?next=%2Flogs`);
    expect((await run(`https://${PUBLIC}/api/memory`, { host: PUBLIC })).status).toBe(401);
  });

  it("lets the sign-in page, the sign-in call, the health probe and the tab icon through", async () => {
    for (const path of ["/login", "/api/login", "/api/health", "/icon.svg"]) {
      expect((await run(`https://${PUBLIC}${path}`, { host: PUBLIC })).status).toBe(200);
    }
  });

  it("lets a signed-in user through, and refuses a forged cookie", async () => {
    const ok = await run(`https://${PUBLIC}/logs`, { host: PUBLIC, cookie: await cookieFor("alice") });
    expect(ok.status).toBe(200);
    const forged = await run(`https://${PUBLIC}/logs`, {
      host: PUBLIC,
      cookie: `${SESSION_COOKIE}=alice.9999999999.${"0".repeat(64)}`,
    });
    expect(forged.status).toBe(307);
  });

  it("refuses a host that is neither this machine nor a public host", async () => {
    expect((await run("https://evil.example/logs", { host: "evil.example" })).status).toBe(403);
    const lookalike = `${PUBLIC}.evil.example`;
    expect((await run(`https://${lookalike}/`, { host: lookalike })).status).toBe(403);
  });

  it("also asks for the login on this machine (the login does not depend on the host)", async () => {
    expect((await run("http://127.0.0.1:8502/logs", { host: "127.0.0.1:8502" })).status).toBe(307);
  });

  it("fails closed when it is not set up", async () => {
    const response = await run("http://127.0.0.1:8502/logs", { host: "127.0.0.1:8502" }, { SESSION_SECRET: "short" });
    expect(response.status).toBe(500);
  });
});
