import { describe, expect, it } from "vitest";

import {
  checkStateChanging,
  isAllowedHost,
  isLoopbackHost,
  isNoteId,
  isReportId,
  isSessionId,
  userMessage,
} from "@/lib/server/guard";

const headers = (init: Record<string, string>) => new Headers(init);

describe("isLoopbackHost (DNS rebinding)", () => {
  for (const host of ["127.0.0.1:8502", "localhost:8502", "LOCALHOST", "[::1]:8502", "127.0.0.1"]) {
    it(`accepts ${host}`, () => {
      expect(isLoopbackHost(host)).toBe(true);
    });
  }

  for (const host of [
    null,
    "",
    "evil.example",
    "evil.example:8502",
    "127.0.0.1.evil.example",
    "localhost.evil.example:8502",
    "192.168.1.5:8502",
    "0.0.0.0:8502",
  ]) {
    it(`refuses ${host === null ? "no Host header" : `"${host}"`}`, () => {
      expect(isLoopbackHost(host)).toBe(false);
    });
  }
});

describe("checkStateChanging (CSRF)", () => {
  const own = { host: "127.0.0.1:8502", "x-requested-with": "job-fit-web" };

  it("accepts the app's own page", () => {
    expect(checkStateChanging(headers({ ...own, origin: "http://127.0.0.1:8502" })).ok).toBe(true);
  });

  it("accepts a browser that says same-origin and sends no Origin", () => {
    expect(checkStateChanging(headers({ ...own, "sec-fetch-site": "same-origin" })).ok).toBe(true);
  });

  it("refuses another site's Origin", () => {
    const result = checkStateChanging(headers({ ...own, origin: "https://evil.example" }));
    expect(result).toMatchObject({ ok: false, status: 403 });
  });

  it("refuses another port on the same machine", () => {
    expect(checkStateChanging(headers({ ...own, origin: "http://127.0.0.1:9999" })).ok).toBe(false);
  });

  it("refuses an Origin that is not a URL", () => {
    expect(checkStateChanging(headers({ ...own, origin: "null" })).ok).toBe(false);
  });

  it("refuses a request that says nothing about where it came from", () => {
    expect(checkStateChanging(headers(own)).ok).toBe(false);
  });

  it("a wrong Origin wins over a same-origin hint", () => {
    const result = checkStateChanging(
      headers({ ...own, origin: "https://evil.example", "sec-fetch-site": "same-origin" }),
    );
    expect(result.ok).toBe(false);
  });

  it("refuses a call without the custom header", () => {
    const result = checkStateChanging(headers({ host: "127.0.0.1:8502", origin: "http://127.0.0.1:8502" }));
    expect(result).toMatchObject({ ok: false, status: 403 });
  });
});

describe("id checks", () => {
  it("session and report ids are 32 lower-case hex characters", () => {
    const id = "0123456789abcdef0123456789abcdef";
    expect(isSessionId(id)).toBe(true);
    expect(isReportId(id)).toBe(true);
    for (const bad of ["", id.toUpperCase(), `${id}0`, id.slice(1), "../etc/passwd", `${id}/..`, "a b"]) {
      expect(isSessionId(bad)).toBe(false);
    }
  });

  it("note ids are uuids", () => {
    expect(isNoteId("123e4567-e89b-12d3-a456-426614174000")).toBe(true);
    for (const bad of ["", "123", "../x", "123e4567-e89b-12d3-a456-426614174000/x"]) {
      expect(isNoteId(bad)).toBe(false);
    }
  });
});

describe("userMessage", () => {
  it("gives our own codes a fixed text", () => {
    expect(userMessage(413)).toMatch(/upload limit/);
    expect(userMessage(409)).toMatch(/still answering/);
  });

  it("never passes a backend failure through", () => {
    expect(userMessage(500)).toBe("The backend failed this request. Please try again.");
    expect(userMessage(502)).toBe(userMessage(500));
  });
});

describe("isAllowedHost (a tunnel's public name)", () => {
  const hosts = ["app.trycloudflare.com"];

  it("accepts this machine and the configured public host (any case, any port)", () => {
    expect(isAllowedHost("127.0.0.1:8502", hosts)).toBe(true);
    expect(isAllowedHost("app.trycloudflare.com", hosts)).toBe(true);
    expect(isAllowedHost("APP.trycloudflare.com:443", hosts)).toBe(true);
  });

  it.each([null, "", "evil.example", "app.trycloudflare.com.evil.example", "xapp.trycloudflare.com", "other.trycloudflare.com"])(
    "refuses %s",
    (host) => {
      expect(isAllowedHost(host, hosts)).toBe(false);
    },
  );

  it("refuses every public name when none is configured", () => {
    expect(isAllowedHost("app.trycloudflare.com", [])).toBe(false);
  });
});
