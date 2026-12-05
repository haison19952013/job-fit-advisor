import { describe, expect, it } from "vitest";

import { ConfigError, parseConfig } from "@/lib/server/config";

const good = {
  BACKEND_URL: "http://127.0.0.1:8000",
  USER_API_KEY: "k-secret",
  REQUEST_TIMEOUT_S: "300",
  MAX_UPLOAD_BYTES: "5242880",
};

describe("parseConfig", () => {
  it("reads the launcher's values", () => {
    expect(parseConfig(good)).toEqual({
      backendUrl: "http://127.0.0.1:8000",
      apiKey: "k-secret",
      publicHosts: [],
      requestTimeoutMs: 300_000,
      maxUploadBytes: 5_242_880,
    });
  });

  it.each(Object.keys(good))("stops and names %s when it is missing", (name) => {
    const env: Record<string, string | undefined> = { ...good };
    delete env[name];
    expect(() => parseConfig(env)).toThrow(new RegExp(name));
  });

  it("never puts the key in an error message", () => {
    try {
      parseConfig({ ...good, BACKEND_URL: "http://evil.example" });
    } catch (error) {
      expect((error as Error).message).not.toContain("k-secret");
    }
  });

  it.each(["https://127.0.0.1:8000", "http://evil.example", "http://127.0.0.1.evil.example", "not a url", "ftp://127.0.0.1"])(
    "refuses a backend that is not the local one: %s",
    (url) => {
      expect(() => parseConfig({ ...good, BACKEND_URL: url })).toThrow(ConfigError);
    },
  );

  it.each(["0", "-1", "1.5", "abc"])("refuses a bad number %s", (value) => {
    expect(() => parseConfig({ ...good, REQUEST_TIMEOUT_S: value })).toThrow(ConfigError);
    expect(() => parseConfig({ ...good, MAX_UPLOAD_BYTES: value })).toThrow(ConfigError);
  });
});

describe("login mode", () => {
  const login = {
    BACKEND_URL: good.BACKEND_URL,
    REQUEST_TIMEOUT_S: good.REQUEST_TIMEOUT_S,
    MAX_UPLOAD_BYTES: good.MAX_UPLOAD_BYTES,
    WEB_USERS_FILE: "/data/web_users.json",
    SESSION_SECRET: "s".repeat(32),
  };

  it("needs no single-user key and reads the public hosts", () => {
    const cfg = parseConfig({ ...login, PUBLIC_HOSTS: "App.trycloudflare.com, b.trycloudflare.com" });
    expect(cfg.apiKey).toBeUndefined();
    expect(cfg.login).toEqual({ usersFile: "/data/web_users.json", sessionSecret: "s".repeat(32) });
    expect(cfg.publicHosts).toEqual(["app.trycloudflare.com", "b.trycloudflare.com"]);
  });

  it("stops without a long enough session secret", () => {
    expect(() => parseConfig({ ...login, SESSION_SECRET: undefined })).toThrow(/SESSION_SECRET/);
    expect(() => parseConfig({ ...login, SESSION_SECRET: "short" })).toThrow(/SESSION_SECRET/);
  });

  it("refuses a public host in single-user mode (a public address must not open an app without a login)", () => {
    expect(() => parseConfig({ ...good, PUBLIC_HOSTS: "app.trycloudflare.com" })).toThrow(/needs a login/);
  });

  it.each(["https://app.example.com", "app.example.com:8502", "localhost", "evil/x.com", "a b.com"])(
    "refuses a public host that is not a plain host name: %s",
    (host) => {
      expect(() => parseConfig({ ...login, PUBLIC_HOSTS: host })).toThrow(ConfigError);
    },
  );
});
