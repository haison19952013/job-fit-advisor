"use client";

import { Briefcase, Laptop, Moon, PanelLeft, ScrollText, Brain, Sun } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useTheme } from "next-themes";
import { type ReactNode, useState, useSyncExternalStore } from "react";

import { NewChatLink, RecentChats } from "@/components/chat/chat-sidebar";
import { cn } from "@/lib/utils";

const PAGES = [
  { href: "/logs", label: "Logs", icon: ScrollText },
  { href: "/memory", label: "Memory", icon: Brain },
];

const THEMES = [
  { name: "system", label: "System", icon: Laptop },
  { name: "light", label: "Light", icon: Sun },
  { name: "dark", label: "Dark", icon: Moon },
] as const;

function ThemeSwitch() {
  const { theme, setTheme } = useTheme();
  // false while the server renders, true in the browser: the saved theme is only known there.
  const mounted = useSyncExternalStore(
    () => () => {},
    () => true,
    () => false,
  );
  return (
    <div role="group" aria-label="Colour theme" className="flex rounded-lg bg-muted p-0.5 text-xs">
      {THEMES.map(({ name, label, icon: Icon }) => (
        <button
          key={name}
          type="button"
          onClick={() => setTheme(name)}
          aria-pressed={mounted && theme === name}
          className="flex flex-1 items-center justify-center gap-1.5 rounded-md px-2 py-1.5 text-muted-foreground transition-colors hover:text-foreground aria-pressed:bg-card aria-pressed:text-foreground aria-pressed:shadow-sm"
        >
          <Icon className="size-3.5" aria-hidden="true" />
          {label}
        </button>
      ))}
    </div>
  );
}

/**
 * One sidebar, laid out like a chat product's: the brand and a button to fold the bar away, then "New chat" and
 * the other pages, then the list of recent chats filling the middle, then the theme at the bottom. On a wide
 * screen it folds to nothing (a button brings it back); on a narrow one it is a bar that opens downwards.
 */
export function Shell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [collapsed, setCollapsed] = useState(false); // wide screens
  const [open, setOpen] = useState(false); // narrow screens

  return (
    <div className="flex min-h-dvh flex-col md:flex-row">
      <aside
        className={cn(
          "flex shrink-0 flex-col border-b border-border bg-card/80 backdrop-blur md:sticky md:top-0 md:h-dvh md:w-72 md:border-r md:border-b-0",
          collapsed && "md:hidden",
        )}
      >
        <div className="flex items-center justify-between gap-3 p-4 pb-3">
          <div className="flex items-center gap-2.5">
            <span className="flex size-8 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm">
              <Briefcase className="size-4" aria-hidden="true" />
            </span>
            <span className="text-base font-semibold tracking-tight">Fitwise</span>
          </div>
          <button
            type="button"
            aria-label={open ? "Close the menu" : "Open the menu"}
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
            className="rounded-lg p-2 text-muted-foreground hover:bg-muted hover:text-foreground md:hidden"
          >
            <PanelLeft className="size-4" aria-hidden="true" />
          </button>
          <button
            type="button"
            aria-label="Fold the sidebar away"
            onClick={() => setCollapsed(true)}
            className="hidden rounded-lg p-2 text-muted-foreground hover:bg-muted hover:text-foreground md:inline-flex"
          >
            <PanelLeft className="size-4" aria-hidden="true" />
          </button>
        </div>

        <div className={cn("min-h-0 flex-1 flex-col gap-4 px-3 pb-3", open ? "flex" : "hidden", "md:flex")}>
          <nav aria-label="Main" className="space-y-0.5">
            <NewChatLink />
            {PAGES.map(({ href, label, icon: Icon }) => {
              const active = pathname === href || pathname.startsWith(`${href}/`);
              return (
                <Link
                  key={href}
                  href={href}
                  aria-current={active ? "page" : undefined}
                  className="flex items-center gap-2.5 rounded-full px-3 py-2 text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground aria-[current=page]:bg-muted aria-[current=page]:font-medium aria-[current=page]:text-foreground"
                >
                  <Icon className="size-4" aria-hidden="true" />
                  {label}
                </Link>
              );
            })}
          </nav>
          <RecentChats />
          <div className="mt-auto pt-2">
            <ThemeSwitch />
          </div>
        </div>
      </aside>

      <main className="relative min-w-0 flex-1 p-5 md:p-10">
        {collapsed && (
          <button
            type="button"
            aria-label="Open the sidebar"
            onClick={() => setCollapsed(false)}
            className="absolute top-4 left-4 hidden rounded-lg p-2 text-muted-foreground hover:bg-muted hover:text-foreground md:inline-flex"
          >
            <PanelLeft className="size-4" aria-hidden="true" />
          </button>
        )}
        {children}
      </main>
    </div>
  );
}
