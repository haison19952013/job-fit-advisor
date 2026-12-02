"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useTheme } from "next-themes";
import { type ReactNode, useSyncExternalStore } from "react";

const NAV = [
  { href: "/chat", label: "Chat" },
  { href: "/logs", label: "Logs" },
  { href: "/memory", label: "Memory" },
];

const THEMES = ["system", "light", "dark"] as const;

function ThemeSwitch() {
  const { theme, setTheme } = useTheme();
  // false while the server renders, true in the browser: the saved theme is only known there.
  const mounted = useSyncExternalStore(
    () => () => {},
    () => true,
    () => false,
  );
  return (
    <div role="group" aria-label="Colour theme" className="flex rounded-md border border-border p-0.5 text-xs">
      {THEMES.map((name) => (
        <button
          key={name}
          type="button"
          onClick={() => setTheme(name)}
          aria-pressed={mounted && theme === name}
          className="flex-1 rounded px-2 py-1 capitalize text-muted-foreground aria-pressed:bg-muted aria-pressed:text-foreground"
        >
          {name}
        </button>
      ))}
    </div>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  return (
    <div className="flex min-h-dvh flex-col md:flex-row">
      <aside className="flex shrink-0 flex-col gap-4 border-b border-border bg-card p-4 md:w-60 md:border-r md:border-b-0">
        <div>
          <p className="text-sm font-semibold">Job-Fit Advisor</p>
          <p className="text-xs text-muted-foreground">Nothing is sent without your approval.</p>
        </div>
        <nav aria-label="Main" className="flex gap-1 md:flex-col">
          {NAV.map((item) => {
            const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                className="rounded-md px-3 py-2 text-sm text-muted-foreground hover:bg-muted aria-[current=page]:bg-muted aria-[current=page]:font-medium aria-[current=page]:text-foreground"
              >
                {item.label}
              </Link>
            );
          })}
        </nav>
        <div className="md:mt-auto">
          <ThemeSwitch />
        </div>
      </aside>
      <main className="min-w-0 flex-1 p-6 md:p-10">{children}</main>
    </div>
  );
}
