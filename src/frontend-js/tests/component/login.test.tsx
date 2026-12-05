// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LoginForm, safeNext } from "@/components/login-form";

describe("safeNext (where to go after signing in)", () => {
  it("keeps a path on this site", () => {
    expect(safeNext("/logs?session=abc")).toBe("/logs?session=abc");
    expect(safeNext("/chat/0123")).toBe("/chat/0123");
  });

  it.each([null, "", "logs", "https://evil.example", "//evil.example", "/\\evil.example", "javascript:alert(1)"])(
    "falls back to the start page for %s",
    (value) => {
      expect(safeNext(value)).toBe("/");
    },
  );
});

describe("the sign-in form", () => {
  const assign = vi.fn();

  beforeEach(() => {
    assign.mockReset();
    vi.stubGlobal("location", { ...window.location, assign, search: "?next=%2Flogs" });
  });
  afterEach(() => vi.unstubAllGlobals());

  function fill(user: string, password: string) {
    fireEvent.change(screen.getByLabelText("User name"), { target: { value: user } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: password } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  }

  it("posts the credentials with the request header and goes to the page it was sent from", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<LoginForm />);
    fill("alice", "alice-pass");
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/logs"));
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/login");
    expect((init.headers as Record<string, string>)["X-Requested-With"]).toBe("job-fit-web");
    expect(JSON.parse(init.body as string)).toEqual({ username: "alice", password: "alice-pass" });
  });

  it("shows the server's sentence for a wrong password and stays on the page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ error: "Wrong user name or password." }), { status: 401 })),
    );
    render(<LoginForm />);
    fill("alice", "nope");
    expect(await screen.findByRole("alert")).toHaveTextContent("Wrong user name or password.");
    expect(assign).not.toHaveBeenCalled();
  });

  it("says so when the server cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new Error("offline"))));
    render(<LoginForm />);
    fill("alice", "x");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not reach the server.");
  });
});
