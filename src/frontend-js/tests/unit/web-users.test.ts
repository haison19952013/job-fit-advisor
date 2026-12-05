import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import { ConfigError } from "@/lib/server/config";
import { checkPassword, hashPassword, loadUsers } from "@/lib/server/web-users";

const dir = mkdtempSync(join(tmpdir(), "web-users-"));
const fileWith = (name: string, content: string) => {
  const path = join(dir, name);
  writeFileSync(path, content);
  return path;
};

describe("checkPassword", () => {
  it("accepts the right password and nothing else", async () => {
    const users = loadUsers(
      fileWith("ok.json", JSON.stringify({ alice: { password: await hashPassword("correct horse"), api_key: "k".repeat(20) } })),
    );
    expect(await checkPassword(users, "alice", "correct horse")).toBe(true);
    expect(await checkPassword(users, "alice", "correct horsf")).toBe(false);
    expect(await checkPassword(users, "alice", "")).toBe(false);
    expect(await checkPassword(users, "nobody", "correct horse")).toBe(false);
  });

  it("reads a hash written by scripts/add_user.py (same scrypt format)", async () => {
    // made by src/deployment/web_users.py::hash_password("fixture-password")
    const fixture = JSON.parse(
      (await import("node:fs")).readFileSync(new URL("../../../../tests/fixtures/web_users.json", import.meta.url), "utf-8"),
    );
    const users = loadUsers(fileWith("py.json", JSON.stringify(fixture)));
    expect(await checkPassword(users, "fixture", "fixture-password")).toBe(true);
    expect(await checkPassword(users, "fixture", "wrong")).toBe(false);
  });
});

describe("loadUsers", () => {
  it("stops, naming the setting, when the file is missing or broken", () => {
    expect(() => loadUsers(join(dir, "missing.json"))).toThrow(ConfigError);
    expect(() => loadUsers(fileWith("bad.json", "{nope"))).toThrow(ConfigError);
    expect(() => loadUsers(fileWith("shape.json", JSON.stringify({ a: { password: "plain", api_key: "x".repeat(20) } })))).toThrow(
      ConfigError,
    );
  });

  it("never puts a key or hash in an error", () => {
    try {
      loadUsers(fileWith("leak.json", JSON.stringify({ a: { password: "plain-secret", api_key: "KEY-SECRET-KEY-SECRET" } })));
    } catch (error) {
      expect((error as Error).message).not.toMatch(/plain-secret|KEY-SECRET/);
    }
  });
});
