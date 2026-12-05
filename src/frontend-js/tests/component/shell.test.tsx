// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

let pathname = "/logs";
vi.mock("next/navigation", () => ({ usePathname: () => pathname }));
vi.mock("next-themes", () => ({ useTheme: () => ({ theme: "system", setTheme: vi.fn() }) }));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

import { Shell } from "@/components/shell";
import { publish } from "@/lib/chat/session-store";

const ID = "0123456789abcdef0123456789abcdef";
const chats = [{ id: ID, created: "2026-12-01T10:00:00+00:00", title: "score these jobs" }];

beforeEach(() => {
  pathname = "/logs";
  publish({ busy: false, activeId: null });
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(chats), { status: 200 })));
});

describe("the sidebar", () => {
  it("has the brand, New chat, the other pages and the recent chats", async () => {
    render(
      <Shell user={null}>
        <p>page</p>
      </Shell>,
    );
    expect(screen.getByText("Fitwise")).toBeInTheDocument();
    const main = screen.getByRole("navigation", { name: "Main" });
    expect(within(main).getByRole("link", { name: /New chat/ })).toHaveAttribute("href", "/chat");
    expect(within(main).getByRole("link", { name: /Logs/ })).toHaveAttribute("aria-current", "page");
    expect(within(main).getByRole("link", { name: /Memory/ })).not.toHaveAttribute("aria-current");
    const recent = await screen.findByRole("navigation", { name: "Recent chats" });
    expect(within(recent).getByText("score these jobs")).toBeInTheDocument();
    expect(within(recent).getByRole("link")).toHaveAttribute("href", `/chat/${ID}`);
    expect(screen.getByText("page")).toBeInTheDocument();
  });

  it("marks New chat as the current page on a new chat", () => {
    pathname = "/chat";
    render(<Shell user={null}>x</Shell>);
    expect(screen.getByRole("link", { name: /New chat/ })).toHaveAttribute("aria-current", "page");
  });

  it("folds away on a wide screen and comes back", () => {
    const { container } = render(<Shell user={null}>x</Shell>);
    const aside = container.querySelector("aside")!;
    expect(aside.className).not.toContain("md:hidden");
    fireEvent.click(screen.getByRole("button", { name: "Fold the sidebar away" }));
    expect(aside.className).toContain("md:hidden");
    fireEvent.click(screen.getByRole("button", { name: "Open the sidebar" }));
    expect(aside.className).not.toContain("md:hidden");
    expect(screen.queryByRole("button", { name: "Open the sidebar" })).toBeNull();
  });

  it("opens and closes its menu on a narrow screen", () => {
    render(<Shell user={null}>x</Shell>);
    const toggle = screen.getByRole("button", { name: "Open the menu" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(screen.getByRole("button", { name: "Close the menu" })).toHaveAttribute("aria-expanded", "true");
  });

  it("locks New chat and the chat list while a turn runs", async () => {
    render(<Shell user={null}>x</Shell>);
    await screen.findByTitle("score these jobs");
    publish({ busy: true });
    await waitFor(() => expect(screen.queryByRole("link", { name: /New chat/ })).toBeNull());
    expect(screen.queryByTitle("score these jobs")?.tagName).toBe("SPAN");
  });
});

describe("the signed-in user", () => {
  it("is shown with a sign-out button when someone is signed in, and not otherwise", () => {
    const { rerender } = render(<Shell user={null}>x</Shell>);
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
    rerender(<Shell user="bob">x</Shell>);
    expect(screen.getByText("bob")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("signs out with the request header, then loads the sign-in page", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    const fetchMock = vi.fn(
      // eslint-disable-next-line @typescript-eslint/no-unused-vars -- the second parameter types the recorded calls
      async (url: string, _init?: RequestInit) => new Response(url === "/api/logout" ? "{}" : "[]", { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<Shell user="bob">x</Shell>);
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/login"));
    const call = fetchMock.mock.calls.find(([url]) => url === "/api/logout");
    expect(call?.[1]?.method).toBe("POST");
    expect((call?.[1]?.headers as Record<string, string>)["X-Requested-With"]).toBe("job-fit-web");
  });

  it("has no sidebar on the sign-in page (nothing may ask the backend before anyone is signed in)", () => {
    pathname = "/login";
    const { container } = render(<Shell user={null}>x</Shell>);
    expect(container.querySelector("aside")).toBeNull();
    expect(screen.getByText("x")).toBeInTheDocument();
  });
});
