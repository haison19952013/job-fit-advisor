import type { ReactNode } from "react";

// The chat list moved into the shell's sidebar (components/shell.tsx), so this layout adds nothing.
// It can be deleted.
export default function ChatLayout({ children }: { children: ReactNode }) {
  return children;
}
