"use client";

import { Paperclip, SendHorizontal, X } from "lucide-react";
import { type DragEvent, type KeyboardEvent, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { type AttachChoice, kindOf, KIND_TEXT } from "@/lib/chat/labels";
import { MESSAGE_MAX_CHARS } from "@/lib/chat/limits";
import type { Outgoing } from "@/lib/chat/send";

const CHOICES: { value: AttachChoice; label: string }[] = [
  { value: "auto", label: "Auto" },
  { value: "cv", label: "CV" },
  { value: "jd", label: "Job description" },
];

const ACCEPT = ".pdf,.txt";
const isAccepted = (file: File) => /\.(pdf|txt)$/i.test(file.name);

/**
 * The message box with its attachments. Enter sends, Shift+Enter starts a new line. A file with the wrong
 * extension is refused here with a word about it (the server and the backend check again).
 */
export function Composer({ disabled, onSend }: { disabled: boolean; onSend: (message: Outgoing) => void }) {
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [choice, setChoice] = useState<AttachChoice>("auto");
  const [refused, setRefused] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const picker = useRef<HTMLInputElement>(null);

  const add = (incoming: File[]) => {
    const ok = incoming.filter(isAccepted);
    setRefused(ok.length < incoming.length ? "Only .pdf and .txt files can be attached." : null);
    setFiles((current) => [...current, ...ok]);
  };

  const canSend = !disabled && (text.trim().length > 0 || files.length > 0);
  const send = () => {
    if (!canSend) return;
    onSend({ text: text.trim(), files, choice });
    setText("");
    setFiles([]);
  };

  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      send();
    }
  };
  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    setDragging(false);
    if (!disabled) add(Array.from(event.dataTransfer.files));
  };

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
      onDragOver={(event) => {
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
      className={`space-y-2 rounded-2xl border bg-card p-3 ${dragging ? "border-primary" : "border-border"}`}
    >
      {files.length > 0 && (
        <ul aria-label="Attached files" className="flex flex-wrap gap-2">
          {files.map((file, index) => (
            <li
              key={`${file.name}-${index}`}
              className="flex items-center gap-1.5 rounded-full border border-border bg-muted py-0.5 pr-1 pl-3 text-xs"
            >
              <span className="break-all">
                {file.name} · {KIND_TEXT[kindOf(file.name, choice)]}
              </span>
              <button
                type="button"
                aria-label={`Remove ${file.name}`}
                onClick={() => setFiles((current) => current.filter((_, i) => i !== index))}
                className="rounded-full p-1 hover:bg-border"
              >
                <X className="size-3" aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <textarea
        aria-label="Message the advisor"
        placeholder="Message the advisor"
        rows={2}
        maxLength={MESSAGE_MAX_CHARS}
        value={text}
        disabled={disabled}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKey}
        className="block max-h-60 w-full resize-y bg-transparent text-sm outline-none placeholder:text-muted-foreground disabled:opacity-60"
      />
      {refused && (
        <p role="alert" className="text-xs text-danger">
          {refused}
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={picker}
            type="file"
            accept={ACCEPT}
            multiple
            hidden
            onChange={(event) => {
              add(Array.from(event.target.files ?? []));
              event.target.value = "";
            }}
          />
          <Button variant="ghost" disabled={disabled} onClick={() => picker.current?.click()}>
            <Paperclip className="size-4" aria-hidden="true" />
            Attach
          </Button>
          <div role="radiogroup" aria-label="Attached files are" className="flex rounded-md border border-border p-0.5 text-xs">
            {CHOICES.map((option) => (
              <button
                key={option.value}
                type="button"
                role="radio"
                aria-checked={choice === option.value}
                title={option.value === "auto" ? "Auto treats a file with cv, resume or curriculum in its name as your CV." : undefined}
                onClick={() => setChoice(option.value)}
                className="rounded px-2 py-1 text-muted-foreground aria-checked:bg-muted aria-checked:text-foreground"
              >
                {option.label}
              </button>
            ))}
          </div>
        </div>
        <Button variant="primary" type="submit" disabled={!canSend}>
          <SendHorizontal className="size-4" aria-hidden="true" />
          Send
        </Button>
      </div>
    </form>
  );
}
