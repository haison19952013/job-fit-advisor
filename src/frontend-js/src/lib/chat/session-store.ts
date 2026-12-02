import { useSyncExternalStore } from "react";

/**
 * What the chat page tells the sidebar, which is a separate part of the tree: whether a turn is running
 * (the list is locked then, as New session and the chat list are in Streamlit), which chat is open, and a
 * counter that goes up when the list of chats may have changed.
 */
export type Shared = { busy: boolean; activeId: string | null; version: number };

let shared: Shared = { busy: false, activeId: null, version: 0 };
const listeners = new Set<() => void>();

export function publish(change: Partial<Omit<Shared, "version">> & { listChanged?: boolean }) {
  const { listChanged, ...rest } = change;
  const next = { ...shared, ...rest, version: shared.version + (listChanged ? 1 : 0) };
  if (next.busy === shared.busy && next.activeId === shared.activeId && next.version === shared.version) return;
  shared = next;
  for (const listener of listeners) listener();
}

export function useShared(): Shared {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => shared,
    () => shared,
  );
}
