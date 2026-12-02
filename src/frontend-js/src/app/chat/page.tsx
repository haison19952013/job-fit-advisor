import type { Metadata } from "next";

export const metadata: Metadata = { title: "Chat" };

export default function ChatPage() {
  return (
    <section className="mx-auto max-w-3xl">
      <h1 className="text-2xl font-semibold">Chat</h1>
      <p className="mt-2 text-muted-foreground">
        The chat arrives in a later stage. This is the scaffold: layout, theme, security headers and the server-side
        link to the backend.
      </p>
    </section>
  );
}
