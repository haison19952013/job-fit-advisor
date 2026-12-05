import { describe, expect, it } from "vitest";

import { LoginThrottle } from "@/lib/server/throttle";

describe("LoginThrottle", () => {
  it("locks one name after its failures, not the others", () => {
    const t = new LoginThrottle(3, 100, 60);
    for (let i = 0; i < 3; i++) t.failed("alice", 0);
    expect(t.blocked("alice", 1)).toBe(true);
    expect(t.blocked("bob", 1)).toBe(false);
  });

  it("opens again when the window has passed", () => {
    const t = new LoginThrottle(2, 100, 60);
    t.failed("alice", 0);
    t.failed("alice", 0);
    expect(t.blocked("alice", 59)).toBe(true);
    expect(t.blocked("alice", 60)).toBe(false);
  });

  it("a success clears that name", () => {
    const t = new LoginThrottle(3, 100, 60);
    t.failed("alice", 0);
    t.failed("alice", 0);
    t.succeeded("alice");
    t.failed("alice", 1);
    expect(t.blocked("alice", 1)).toBe(false);
  });

  it("locks everyone when many different names fail (a stranger trying names)", () => {
    const t = new LoginThrottle(5, 4, 60);
    for (const name of ["a", "b", "c", "d"]) t.failed(name, 0);
    expect(t.blocked("someone-new", 1)).toBe(true);
    expect(t.blocked("someone-new", 61)).toBe(false);
  });
});
