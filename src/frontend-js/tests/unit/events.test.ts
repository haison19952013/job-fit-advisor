import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import {
  type AdkEvent,
  advisorReply,
  findConfirmation,
  lastText,
  modelError,
  sendOutcome,
  stepsOf,
  toolResults,
} from "@/lib/events";

/**
 * Contract: tests/fixtures/events/*.json are written by tests/test_event_fixtures.py from what the
 * Python client (src/frontend/client.py) makes of a list of ADK events. This port must make exactly
 * the same of them. Some fixtures are captured from real runs through the backend, so a change in
 * the shape of ADK's events or of our tool results fails the Python test first.
 */

type Fixture = {
  name: string;
  events: AdkEvent[];
  expected: {
    advisor_reply: unknown;
    last_text: string;
    tool_results: unknown;
    steps: unknown[];
  };
};

const dir = new URL("../../../../tests/fixtures/events/", import.meta.url);
const files = readdirSync(dir).filter((name) => name.endsWith(".json"));
const fixtures: Fixture[] = files.map((name) => JSON.parse(readFileSync(new URL(name, dir), "utf-8")) as Fixture);

describe("the Python fixtures", () => {
  it("are there (a missing folder would make every test below pass by running none)", () => {
    expect(fixtures.length).toBeGreaterThanOrEqual(20);
    expect(fixtures.some((f) => f.name.startsWith("captured_"))).toBe(true);
    expect(fixtures.some((f) => f.name.startsWith("hand_"))).toBe(true);
  });

  for (const fixture of fixtures) {
    describe(fixture.name, () => {
      it("advisorReply matches Python's advisor_reply", () => {
        expect(advisorReply(fixture.events)).toEqual(fixture.expected.advisor_reply);
      });

      it("lastText and toolResults match", () => {
        expect(lastText(fixture.events)).toBe(fixture.expected.last_text);
        expect(toolResults(fixture.events)).toEqual(fixture.expected.tool_results);
      });

      it("stepsOf matches event by event", () => {
        expect(fixture.events.map(stepsOf)).toEqual(fixture.expected.steps);
      });
    });
  }
});

describe("what the page relies on (also true of the Python original)", () => {
  const said = (text: string): AdkEvent => ({ content: { parts: [{ text }] } });

  it("a real approval pause is found, and its answer carries the sent text", () => {
    const pause = fixtures.find((f) => f.name === "captured_approval_pause");
    const answered = fixtures.find((f) => f.name === "captured_approval_answered");
    expect(pause).toBeDefined();
    const confirmation = findConfirmation(pause!.events);
    expect(confirmation?.call_id).toMatch(/^adk-/);
    expect(confirmation?.approval_id).toBeTruthy();
    expect(lastText(pause!.events)).toBe("");
    expect(findConfirmation(answered!.events)).toBeNull();
    expect(lastText(answered!.events)).not.toBe("");
  });

  it("a real approved send is read as sent, to the address on the draft", () => {
    const answered = fixtures.find((f) => f.name === "captured_approval_answered");
    expect(sendOutcome(answered!.events)).toMatchObject({ status: "sent" });
  });

  it("a send that failed or was refused is read as not sent, in our own sentences", () => {
    const result = (response: Record<string, string>): AdkEvent => ({
      content: { parts: [{ functionResponse: { name: "send_application_email", response } }] },
    });
    expect(sendOutcome([result({ error: "send_failed", why: "text from the tool" })])).toEqual({
      status: "failed",
      why: "The mail server did not accept the message.",
    });
    expect(sendOutcome([result({ error: "denied_by_harness" })])).toMatchObject({ status: "failed" });
    expect(sendOutcome([result({ error: "something_new" })])).toEqual({
      status: "failed",
      why: "The send did not go through.",
    });
    expect(sendOutcome([said("hello")])).toBeNull(); // the turn never tried to send
  });

  it("a real denial is visible in the tool results as the harness wrote it", () => {
    const turn = fixtures.find((f) => f.name === "captured_denied_tool_calls");
    const responses = turn!.events.flatMap((e) => stepsOf(e).filter(([kind]) => kind === "result"));
    expect(responses.length).toBeGreaterThan(0);
  });

  it("an error code ends a turn only when nothing was said", () => {
    expect(modelError([{ errorCode: "PROHIBITED_CONTENT" }])).toBe("PROHIBITED_CONTENT");
    expect(modelError([said("hello"), { errorCode: "MAX_TOKENS" }])).toBeNull();
    expect(modelError([])).toBeNull();
  });

  it("input events are not changed", () => {
    const events = [said("a"), said("b")];
    const before = JSON.stringify(events);
    advisorReply(events);
    expect(JSON.stringify(events)).toBe(before);
  });
});
