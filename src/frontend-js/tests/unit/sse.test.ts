import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import type { AdkEvent } from "@/lib/events";
import { readTurn, TurnFailed } from "@/lib/sse";

const encoder = new TextEncoder();

/** A stream that delivers the given chunks, one per read. */
function streamOf(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  let next = 0;
  return new ReadableStream({
    pull(controller) {
      const chunk = chunks[next++];
      if (chunk === undefined) controller.close();
      else controller.enqueue(chunk);
    },
  });
}

/** The text cut into pieces of `size` bytes (a piece may end inside a multi-byte character). */
function bytesIn(text: string, size: number): Uint8Array[] {
  const bytes = encoder.encode(text);
  const out: Uint8Array[] = [];
  for (let at = 0; at < bytes.length; at += size) out.push(bytes.slice(at, at + size));
  return out;
}

const frame = (event: unknown) => `data: ${JSON.stringify(event)}\n\n`;

describe("readTurn over the frames the backend really sends", () => {
  const dir = new URL("../../../../tests/fixtures/events/", import.meta.url);
  const fixtures = readdirSync(dir)
    .filter((name) => name.endsWith(".json"))
    .map((name) => JSON.parse(readFileSync(new URL(name, dir), "utf-8")) as { name: string; events: AdkEvent[]; sse: string });

  for (const fixture of fixtures) {
    for (const size of [1, 7, 64, 100_000]) {
      it(`${fixture.name}: ${size} bytes at a time gives the same events`, async () => {
        const events = await readTurn(streamOf(bytesIn(fixture.sse, size)));
        expect(events).toEqual(fixture.events);
      });
    }
  }
});

describe("readTurn", () => {
  it("hands each event over as it arrives, not when the stream ends", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    const stream = new ReadableStream<Uint8Array>({
      async start(controller) {
        controller.enqueue(encoder.encode(frame({ n: 1 })));
        await gate; // the backend is still working on the next event
        controller.enqueue(encoder.encode(frame({ n: 2 })));
        controller.close();
      },
    });
    const seen: unknown[] = [];
    const done = readTurn(stream, (event) => seen.push(event));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(seen).toEqual([{ n: 1 }]);
    release();
    expect(await done).toEqual([{ n: 1 }, { n: 2 }]);
    expect(seen).toEqual([{ n: 1 }, { n: 2 }]);
  });

  it("keeps a multi-byte character that is split between two reads", async () => {
    const text = frame({ content: { parts: [{ text: "Zürich — 日本語" }] } });
    // JSON.stringify keeps these characters as they are, so the frame holds raw UTF-8 bytes
    expect(text).toContain("Zürich");
    const events = await readTurn(streamOf(bytesIn(text, 1)));
    expect(events).toEqual([{ content: { parts: [{ text: "Zürich — 日本語" }] } }]);
  });

  it("a frame {error} ends the turn: earlier events were delivered, later ones are not", async () => {
    const seen: unknown[] = [];
    const body = frame({ n: 1 }) + frame({ error: "RuntimeError" }) + frame({ n: 3 });
    const failed = readTurn(streamOf(bytesIn(body, 16)), (event) => seen.push(event));
    await expect(failed).rejects.toBeInstanceOf(TurnFailed);
    await expect(readTurn(streamOf(bytesIn(body, 16)))).rejects.toThrow(
      "the backend failed this turn (RuntimeError)",
    );
    expect(seen).toEqual([{ n: 1 }]);
  });

  it("a last frame without its closing blank line is still read (as Python's line loop does)", async () => {
    const events = await readTurn(streamOf([encoder.encode(`data: ${JSON.stringify({ n: 1 })}`)]));
    expect(events).toEqual([{ n: 1 }]);
  });

  it("an empty stream is no events", async () => {
    expect(await readTurn(streamOf([]))).toEqual([]);
  });

  it("ignores comment lines (keep-alives)", async () => {
    const events = await readTurn(streamOf([encoder.encode(`: keep-alive\n\n${frame({ n: 1 })}`)]));
    expect(events).toEqual([{ n: 1 }]);
  });

  it("a frame that is not JSON fails the turn and stops reading", async () => {
    let cancelled = false;
    const stream = new ReadableStream<Uint8Array>({
      pull(controller) {
        controller.enqueue(encoder.encode("data: {not json\n\n"));
      },
      cancel() {
        cancelled = true;
      },
    });
    await expect(readTurn(stream)).rejects.toThrow();
    expect(cancelled).toBe(true);
  });
});
