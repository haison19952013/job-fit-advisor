import { describe, expect, it } from "vitest";

import { signSession, verifySession } from "@/lib/session";

const SECRET = "s".repeat(40);
const NOW = 1_800_000_000;

describe("the session cookie", () => {
  it("round-trips the user name", async () => {
    const cookie = await signSession("alice", SECRET, NOW);
    expect(await verifySession(cookie, SECRET, NOW + 10)).toBe("alice");
  });

  it("keeps a user name with dots whole", async () => {
    expect(await verifySession(await signSession("a.b-c_d", SECRET, NOW), SECRET, NOW)).toBe("a.b-c_d");
  });

  it("expires", async () => {
    const cookie = await signSession("alice", SECRET, NOW, 60);
    expect(await verifySession(cookie, SECRET, NOW + 59)).toBe("alice");
    expect(await verifySession(cookie, SECRET, NOW + 60)).toBeNull();
  });

  it("is refused under another secret", async () => {
    expect(await verifySession(await signSession("alice", SECRET, NOW), "x".repeat(40), NOW)).toBeNull();
  });

  it("is refused when the user name is changed", async () => {
    const cookie = await signSession("bob", SECRET, NOW);
    expect(await verifySession(cookie.replace("bob", "alice"), SECRET, NOW)).toBeNull();
  });

  it("is refused when the expiry is extended", async () => {
    const [name, expiry, signature] = (await signSession("bob", SECRET, NOW)).split(".");
    expect(await verifySession(`${name}.${Number(expiry) + 99999}.${signature}`, SECRET, NOW)).toBeNull();
  });

  it.each([undefined, "", "alice", "alice.1.2", "..", "alice.99999999999.zz", "alice.99999999999.abc", "a/b.99999999999.00"])(
    "is refused for garbage: %s",
    async (value) => {
      expect(await verifySession(value, SECRET, NOW)).toBeNull();
    },
  );

  it("will not sign a name that is not a plain user name", async () => {
    await expect(signSession("a b", SECRET, NOW)).rejects.toThrow();
    await expect(signSession("../x", SECRET, NOW)).rejects.toThrow();
  });
});
