import type { Metadata } from "next";

export const metadata: Metadata = { title: "Memory" };

export default function MemoryPage() {
  return (
    <section className="mx-auto max-w-3xl">
      <h1 className="text-2xl font-semibold">Memory</h1>
      <p className="mt-2 text-muted-foreground">Notes the advisor saved about you. Arrives in a later stage.</p>
    </section>
  );
}
