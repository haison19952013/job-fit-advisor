"use client";

import { SquarePen } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import { type RecentChat, recentChats } from "@/lib/browser";
import { useShared } from "@/lib/chat/session-store";
import { formatTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const ROW = "flex items-center gap-2.5 rounded-full px-3 py-2 text-sm";

/**
 * "New chat". Never locked: a turn runs on the backend whether or not its page is open, and a chat opened
 * again picks it up ("Still working on your last message...").
 */
export function NewChatLink() {
  const active = usePathname() === "/chat";
  return (
    <Link
      href="/chat"
      aria-current={active ? "page" : undefined}
      className={cn(ROW, "font-medium hover:bg-muted aria-[current=page]:bg-muted")}
    >
      <SquarePen className="size-4" aria-hidden="true" /> New chat
    </Link>
  );
}

/**
 * The ten latest advisor chats. Each shows its first words (the title) and when it was created, in the
 * viewer's own time zone. The open chat is marked and is not a link; every other one can be opened at any
 * time, also while a turn runs.
 */
export function RecentChats() {
  const { activeId, version } = useShared();
  const [chats, setChats] = useState<RecentChat[]>([]);

  useEffect(() => {
    let current = true;
    recentChats()
      .then((list) => current && setChats(list))
      .catch(() => current && setChats([])); // the chat itself reports a backend failure
    return () => {
      current = false;
    };
  }, [version]);

  if (chats.length === 0) return null;
  return (
    <nav aria-label="Recent chats" className="flex min-h-0 flex-1 flex-col">
      <p className="px-3 pb-1 text-xs font-medium text-muted-foreground">Recent chats</p>
      <ul className="-mx-1 min-h-0 flex-1 space-y-0.5 overflow-y-auto px-1">
        {chats.map((chat) => {
          const current = chat.id === activeId;
          const time = formatTime(chat.created, "day");
          const inner = (
            <>
              <span className="block truncate">{chat.title || time}</span>
              {chat.title && <span className="block text-xs text-muted-foreground">{time}</span>}
            </>
          );
          const base = "block rounded-lg px-3 py-1.5 text-sm";
          return (
            <li key={chat.id}>
              {current ? (
                <span aria-current="page" title={chat.title} className={cn(base, "bg-muted font-medium")}>
                  {inner}
                </span>
              ) : (
                <Link href={`/chat/${chat.id}`} title={chat.title} className={cn(base, "hover:bg-muted")}>
                  {inner}
                </Link>
              )}
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/** Both parts together (the shell places them apart, with the other pages between). */
export function ChatSidebar() {
  return (
    <div className="space-y-2">
      <NewChatLink />
      <RecentChats />
    </div>
  );
}
