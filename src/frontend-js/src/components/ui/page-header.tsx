import type { ComponentType, ReactNode } from "react";

/** The title block shared by the Logs and Memory pages: an accent icon, the title, one line of help. */
export function PageHeader({
  icon: Icon,
  title,
  children,
}: {
  icon: ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
  title: string;
  children: ReactNode;
}) {
  return (
    <header className="flex items-start gap-3.5">
      <span className="mt-0.5 flex size-10 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
        <Icon className="size-5" aria-hidden />
      </span>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{children}</p>
      </div>
    </header>
  );
}
