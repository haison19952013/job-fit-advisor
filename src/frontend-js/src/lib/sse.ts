import { createParser } from "eventsource-parser";

import type { AdkEvent } from "./events";

/**
 * Reads the backend's turn stream (`POST /ai/run/stream`, server-sent events: one `data: {json}`
 * frame per ADK event). A port of the stream loop in `BackendClient._run` (src/frontend/client.py):
 * each event goes to `onEvent` as it arrives, and a frame `{"error": ...}` means the backend failed
 * after the stream had started, which ends the turn with an error.
 *
 * The browser's EventSource cannot be used: it only does GET, and a turn is a POST.
 */

export class TurnFailed extends Error {
  constructor(public readonly code: string) {
    super(`the backend failed this turn (${code})`);
    this.name = "TurnFailed";
  }
}

export async function readTurn(
  stream: ReadableStream<Uint8Array>,
  onEvent?: (event: AdkEvent) => void,
): Promise<AdkEvent[]> {
  const events: AdkEvent[] = [];
  let failure: TurnFailed | undefined;
  const parser = createParser({
    onEvent(message) {
      if (failure) return;
      const event = JSON.parse(message.data) as AdkEvent;
      if ("error" in event) {
        failure = new TurnFailed(String(event.error));
        return;
      }
      events.push(event);
      onEvent?.(event);
    },
  });

  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let finished = false;
  try {
    while (!failure) {
      const { done, value } = await reader.read();
      if (done) {
        finished = true;
        // Python's line loop handles a last frame that lacks its closing blank line; so do we.
        parser.feed(`${decoder.decode()}\n\n`);
        break;
      }
      parser.feed(decoder.decode(value, { stream: true }));
    }
  } finally {
    if (!finished) await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
  if (failure) throw failure;
  return events;
}
