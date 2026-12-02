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
      <Shell>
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
    render(<Shell>x</Shell>);
    expect(screen.getByRole("link", { name: /New chat/ })).toHaveAttribute("aria-current", "page");
  });

  it("folds away on a wide screen and comes back", () => {
    const { container } = render(<Shell>x</Shell>);
    const aside = container.querySelector("aside")!;
    expect(aside.className).not.toContain("md:hidden");
    fireEvent.click(screen.getByRole("button", { name: "Fold the sidebar away" }));
    expect(aside.className).toContain("md:hidden");
    fireEvent.click(screen.getByRole("button", { name: "Open the sidebar" }));
    expect(aside.className).not.toContain("md:hidden");
    expect(screen.queryByRole("button", { name: "Open the sidebar" })).toBeNull();
  });

  it("opens and closes its menu on a narrow screen", () => {
    render(<Shell>x</Shell>);
    const toggle = screen.getByRole("button", { name: "Open the menu" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(screen.getByRole("button", { name: "Close the menu" })).toHaveAttribute("aria-expanded", "true");
  });

  it("locks New chat and the chat list while a turn runs", async () => {
    render(<Shell>x</Shell>);
    await screen.findByTitle("score these jobs");
    publish({ busy: true });
    await waitFor(() => expect(screen.queryByRole("link", { name: /New chat/ })).toBeNull());
    expect(screen.queryByTitle("score these jobs")?.tagName).toBe("SPAN");
  });
});
