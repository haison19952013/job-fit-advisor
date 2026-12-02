import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { ChatView } from "@/components/chat/chat-view";
import { Notice } from "@/components/ui/notice";
import { BackendError } from "@/lib/server/api";
import { isSessionId } from "@/lib/server/guard";
import { openChat } from "@/lib/server/open-chat";
import { explainFailure } from "@/lib/server/respond";

export const metadata: Metadata = { title: "Chat" };
export const dynamic = "force-dynamic"; // the chat is read again on every visit

type Loaded = { chat: Awaited<ReturnType<typeof openChat>> } | { problem: string } | { missing: true };

async function load(sessionId: string): Promise<Loaded> {
  try {
    return { chat: await openChat(sessionId) };
  } catch (error) {
    if (error instanceof BackendError && error.status === 404) return { missing: true };
    return { problem: explainFailure(error).message };
  }
}

export default async function OpenChatPage({ params }: { params: Promise<{ sessionId: string }> }) {
  const { sessionId } = await params;
  if (!isSessionId(sessionId)) notFound();
  const loaded = await load(sessionId);
  if ("missing" in loaded) notFound();
  if ("problem" in loaded) {
    return (
      <Notice tone="error" title="That chat could not be opened">
        {loaded.problem}{" "}
        <Link href="/chat" className="underline underline-offset-2">
          Start a new chat
        </Link>
      </Notice>
    );
  }
  return <ChatView key={sessionId} init={loaded.chat} />;
}
