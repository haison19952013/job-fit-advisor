"use client";

import { FileText, Paperclip, SendHorizontal, X } from "lucide-react";
import { type DragEvent, type KeyboardEvent, useRef, useState } from "react";

import {
  Attachment,
  AttachmentAction,
  AttachmentActions,
  AttachmentContent,
  AttachmentDescription,
  AttachmentMedia,
  AttachmentTitle,
} from "@/components/ui/attachment";
import { Button } from "@/components/ui/button";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupTextarea } from "@/components/ui/input-group";
import { type AttachChoice, kindOf, KIND_TEXT } from "@/lib/chat/labels";
import { MESSAGE_MAX_CHARS } from "@/lib/chat/limits";
import type { Outgoing } from "@/lib/chat/send";
import { cn } from "@/lib/utils";

const CHOICES: { value: AttachChoice; label: string }[] = [
  { value: "auto", label: "Auto" },
  { value: "cv", label: "CV" },
  { value: "jd", label: "Job description" },
];

const ACCEPT = ".pdf,.txt";
const isAccepted = (file: File) => /\.(pdf|txt)$/i.test(file.name);

type Props = {
  disabled: boolean;
  onSend: (message: Outgoing) => void;
  /** The draft. It lives in the chat page so the example prompts of a new chat can fill it. */
  value: string;
  onValueChange: (value: string) => void;
};

/**
 * The message box with its attachments. Enter sends, Shift+Enter starts a new line. A file with the wrong
 * extension is refused here with a word about it (the server and the backend check again).
 */
export function Composer({ disabled, onSend, value, onValueChange }: Props) {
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

  const canSend = !disabled && (value.trim().length > 0 || files.length > 0);
  const send = () => {
    if (!canSend) return;
    onSend({ text: value.trim(), files, choice });
    onValueChange("");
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
      className="space-y-1.5"
    >
      <InputGroup
        className={cn(
          "rounded-2xl border-border bg-card shadow-sm transition-shadow dark:bg-card",
          // shadcn dims the whole group when ANY child is disabled (the empty-message Send button is); it stays
          // as it is, and the locked message box says why in its placeholder instead
          "has-disabled:bg-card has-disabled:opacity-100 dark:has-disabled:bg-card",
          "focus-within:shadow-md",
          dragging && "border-primary ring-3 ring-primary/30",
        )}
      >
        {files.length > 0 && (
          <InputGroupAddon align="block-start" className="cursor-default">
            <ul aria-label="Attached files" className="flex w-full flex-wrap gap-2">
              {files.map((file, index) => (
                <li key={`${file.name}-${index}`} className="max-w-full">
                  <Attachment size="xs">
                    <AttachmentMedia>
                      <FileText aria-hidden="true" />
                    </AttachmentMedia>
                    <AttachmentContent>
                      <AttachmentTitle>{file.name}</AttachmentTitle>
                      <AttachmentDescription>{KIND_TEXT[kindOf(file.name, choice)]}</AttachmentDescription>
                    </AttachmentContent>
                    <AttachmentActions>
                      <AttachmentAction
                        aria-label={`Remove ${file.name}`}
                        onClick={() => setFiles((current) => current.filter((_, i) => i !== index))}
                      >
                        <X aria-hidden="true" />
                      </AttachmentAction>
                    </AttachmentActions>
                  </Attachment>
                </li>
              ))}
            </ul>
          </InputGroupAddon>
        )}
        <InputGroupTextarea
          aria-label="Message the advisor"
          placeholder={
            disabled ? "The advisor is working..." : "Message the advisor, or drop your CV and the job descriptions here"
          }
          rows={2}
          maxLength={MESSAGE_MAX_CHARS}
          value={value}
          disabled={disabled}
          onChange={(event) => onValueChange(event.target.value)}
          onKeyDown={onKey}
          className="max-h-60 min-h-14 px-4 text-sm disabled:cursor-not-allowed disabled:opacity-100"
        />
        <InputGroupAddon align="block-end" className="flex-wrap justify-between gap-2 px-3 pb-2.5">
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
            <Button variant="ghost" size="sm" disabled={disabled} onClick={() => picker.current?.click()}>
              <Paperclip aria-hidden="true" />
              Attach
            </Button>
            <div role="radiogroup" aria-label="Attached files are" className="flex rounded-lg bg-muted p-0.5 text-xs">
              {CHOICES.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  role="radio"
                  aria-checked={choice === option.value}
                  title={
                    option.value === "auto"
                      ? "Auto treats a file with cv, resume or curriculum in its name as your CV."
                      : undefined
                  }
                  onClick={() => setChoice(option.value)}
                  className="rounded-md px-2.5 py-1 text-muted-foreground transition-colors hover:text-foreground aria-checked:bg-card aria-checked:text-foreground aria-checked:shadow-sm"
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>
          <InputGroupButton type="submit" variant="default" size="icon-sm" disabled={!canSend} aria-label="Send">
            <SendHorizontal aria-hidden="true" />
          </InputGroupButton>
        </InputGroupAddon>
      </InputGroup>
      {refused && (
        <p role="alert" className="px-2 text-xs text-danger">
          {refused}
        </p>
      )}
    </form>
  );
}
