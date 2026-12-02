import type { ReactNode } from "react";

import { cn } from "./cn";

type NoticeTone = "info" | "error";

const TONES: Record<NoticeTone, string> = {
  info: "border-border bg-muted text-foreground",
  error: "border-danger/40 bg-danger/10 text-foreground",
};

/** A message that stands on its own on the page: an empty list, a service that is down, an error. */
export function Notice({
  tone = "info",
  title,
  children,
}: {
  tone?: NoticeTone;
  title?: string;
  children?: ReactNode;
}) {
  return (
    <div role={tone === "error" ? "alert" : "status"} className={cn("rounded-2xl border p-4 text-sm", TONES[tone])}>
      {title && <p className="font-medium">{title}</p>}
      {children && <div className={cn("text-muted-foreground", title && "mt-1")}>{children}</div>}
    </div>
  );
}
