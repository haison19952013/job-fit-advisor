"use client";

import { MessageSquare, Plus } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { type RecentChat, recentChats } from "@/lib/browser";
import { useShared } from "@/lib/chat/session-store";
import { formatTime } from "@/lib/format";

/**
 * New session and the ten latest chats, each named by when it was created (the first words are the hover
 * text). Locked while a turn runs, because leaving a chat mid-turn would hide its answer.
 */
export function ChatSidebar() {
  const { busy, activeId, version } = useShared();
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

  const item = "flex items-center gap-2 rounded-md px-3 py-1.5 text-sm";
  return (
    <nav aria-label="Chats" className="space-y-2 text-sm">
      {busy ? (
        <span aria-disabled="true" className={`${item} border border-border opacity-50`}>
          <Plus className="size-4" aria-hidden="true" /> New session
        </span>
      ) : (
        <Link href="/chat" className={`${item} border border-border hover:bg-muted`}>
          <Plus className="size-4" aria-hidden="true" /> New session
        </Link>
      )}
      {chats.length > 0 && <p className="px-3 pt-2 text-xs text-muted-foreground">Recent chats</p>}
      <ul className="space-y-0.5">
        {chats.map((chat) => {
          const current = chat.id === activeId;
          const label = formatTime(chat.created, "day");
          return (
            <li key={chat.id}>
              {busy || current ? (
                <span
                  aria-current={current ? "page" : undefined}
                  aria-disabled={busy && !current ? "true" : undefined}
                  title={chat.title}
                  className={`${item} ${current ? "bg-muted font-medium" : "opacity-50"}`}
                >
                  <MessageSquare className="size-4" aria-hidden="true" /> {label}
                </span>
              ) : (
                <Link href={`/chat/${chat.id}`} title={chat.title} className={`${item} text-muted-foreground hover:bg-muted`}>
                  <MessageSquare className="size-4" aria-hidden="true" /> {label}
                </Link>
              )}
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
