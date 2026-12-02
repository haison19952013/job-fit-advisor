import type { Metadata } from "next";
import Link from "next/link";

import { NoteList } from "@/components/memory/note-list";
import { Notice } from "@/components/ui/notice";
import type { Note } from "@/lib/schemas";
import { BackendError, listNotes } from "@/lib/server/api";
import { explainFailure } from "@/lib/server/respond";

export const metadata: Metadata = { title: "Memory" };
export const dynamic = "force-dynamic"; // notes are read again on every visit

type Loaded = { notes: Note[] } | { off: true } | { problem: string };

async function load(): Promise<Loaded> {
  try {
    return { notes: await listNotes() };
  } catch (error) {
    // 503 is the backend saying memory is switched off or Qdrant is down: not an error of this page
    if (error instanceof BackendError && error.status === 503) return { off: true };
    return { problem: explainFailure(error).message };
  }
}

export default async function MemoryPage() {
  const loaded = await load();
  return (
    <section className="mx-auto max-w-3xl space-y-4">
      <header>
        <h1 className="text-2xl font-semibold">Memory</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Short notes the advisor saved from what you told it. It uses them in later chats. Delete any note you do not
          want kept.
        </p>
      </header>

      {"problem" in loaded ? (
        <Notice tone="error" title="Your notes could not be loaded">
          {loaded.problem}
        </Notice>
      ) : "off" in loaded ? (
        <Notice title="Long-term memory is not running">
          Is Qdrant up? See <code className="font-mono">src/deployment/compose.yaml</code>. Chatting still works
          without it.
        </Notice>
      ) : loaded.notes.length === 0 ? (
        <Notice title="Nothing saved yet">
          Tell the advisor about your background or what you are looking for, in the{" "}
          <Link href="/chat" className="underline underline-offset-2">
            chat
          </Link>
          .
        </Notice>
      ) : (
        <NoteList notes={loaded.notes} />
      )}
    </section>
  );
}
