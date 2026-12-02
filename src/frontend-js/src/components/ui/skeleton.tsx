import { cn } from "./cn";

/** A grey placeholder shown while a server page waits for the backend. */
export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden className={cn("animate-pulse rounded-xl bg-muted", className)} />;
}

/** The shape of a list page while it loads: a title, then a few cards. */
export function ListSkeleton({ label }: { label: string }) {
  return (
    <section className="mx-auto max-w-4xl space-y-4" aria-busy="true">
      <p className="sr-only" role="status">
        Loading {label}…
      </p>
      <Skeleton className="h-8 w-40" />
      <Skeleton className="h-24" />
      <Skeleton className="h-24" />
      <Skeleton className="h-24" />
    </section>
  );
}
