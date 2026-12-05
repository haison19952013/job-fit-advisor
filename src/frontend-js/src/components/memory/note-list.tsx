"use client";

import { Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { LocalTime } from "@/components/local-time";
import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { deleteNote } from "@/lib/browser";
import type { Note } from "@/lib/schemas";

/**
 * The notes the advisor saved about the user. The text is the user's own words as the model kept
 * them, so it is shown as plain text. Deleting asks first, in place; this page is the only way a note
 * is ever removed (the advisor has no delete tool).
 */
export function NoteList({ notes }: { notes: Note[] }) {
  const router = useRouter();
  const [asking, setAsking] = useState<string | null>(null); // the note we are asking about
  const [gone, setGone] = useState<ReadonlySet<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const [working, setWorking] = useState(false);

  async function remove(id: string) {
    setWorking(true);
    setError(null);
    const outcome = await deleteNote(id);
    setWorking(false);
    if (!outcome.ok) {
      setError(outcome.message);
      return;
    }
    setAsking(null);
    setGone((previous) => new Set(previous).add(id));
    startTransition(() => router.refresh());
  }

  const shown = notes.filter((note) => !gone.has(note.id));
  if (shown.length === 0) return null;

  return (
    <>
      {error && (
        <p role="alert" className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-sm">
          {error}
        </p>
      )}
      <ul className="space-y-3" aria-busy={pending || working}>
        {shown.map((note) => (
          <li
            key={note.id}
            className="rounded-2xl border border-border bg-card p-4 shadow-sm transition-shadow hover:shadow-md"
          >
            <p className="whitespace-pre-wrap break-words text-[0.95rem] leading-relaxed">{note.note}</p>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3">
              <p className="flex items-center gap-2 text-xs text-muted-foreground">
                <Pill tone="muted">{note.kind}</Pill>
                <span>
                  saved <LocalTime value={note.created_at} style="minute" />
                </span>
              </p>
              {asking === note.id ? (
                <div className="flex items-center gap-2" role="group" aria-label="Confirm deleting this note">
                  <span className="text-sm">Delete this note?</span>
                  <Button variant="ghost" onClick={() => setAsking(null)} disabled={working}>
                    Cancel
                  </Button>
                  <Button variant="destructive" onClick={() => remove(note.id)} disabled={working} autoFocus>
                    {working ? "Deleting…" : "Delete"}
                  </Button>
                </div>
              ) : (
                <Button
                  variant="ghost"
                  onClick={() => {
                    setError(null);
                    setAsking(note.id);
                  }}
                  aria-label={`Delete note: ${note.note.slice(0, 40)}`}
                >
                  <Trash2 className="size-4" aria-hidden /> Delete
                </Button>
              )}
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}
