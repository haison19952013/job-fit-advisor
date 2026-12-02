import type { Metadata } from "next";

export const metadata: Metadata = { title: "Logs" };

export default function LogsPage() {
  return (
    <section className="mx-auto max-w-4xl">
      <h1 className="text-2xl font-semibold">Logs</h1>
      <p className="mt-2 text-muted-foreground">What the harness decided on every tool call. Arrives in a later stage.</p>
    </section>
  );
}
