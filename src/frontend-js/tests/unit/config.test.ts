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
