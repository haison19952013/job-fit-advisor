/**
 * What the page needs from the advisor's streamed ADK events. A 1:1 port of the parsing functions in
 * src/frontend/client.py (tool_results, steps_of, last_text, find_confirmation, model_error,
 * advisor_reply), so the two frontends read a turn the same way. tests/unit/events.test.ts runs this
 * file over the fixtures in tests/fixtures/events/ that the Python side produced and requires
 * identical output.
 *
 * Differences from Python are only the language's: result field names stay snake_case (`report_id`,
 * `apply_name`, `call_id`, `approval_id`) on purpose, so a fixture compares byte for byte.
 */

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type JsonObject = { [key: string]: Json };

/** One ADK event, as the backend serialises it (camelCase, no nulls; snake_case is still accepted). */
export type AdkEvent = JsonObject;

export type StepKind = "call" | "result";
export type Step = [StepKind, string];

export type Confirmation = { call_id: Json; approval_id: Json };

export type Suggestion = { label: string; query: string };

export type AdvisorReply = {
  error: string | null;
  text: string;
  report_id: Json;
  confirmation: Confirmation | null;
  apply_name: Json;
  suggestions: Json;
};

/** Python's truthiness for what the events hold: null, "", 0, false, {} and [] are all "empty". */
function truthy(value: Json | undefined): value is Json {
  if (value === undefined || value === null || value === false || value === 0 || value === "") return false;
  if (Array.isArray(value)) return value.length > 0;
  if (typeof value === "object") return Object.keys(value).length > 0;
  return true;
}

function isObject(value: Json | undefined): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** `a or b` as Python evaluates it: the first value that is not empty, else the last one. */
function either(first: Json | undefined, second: Json | undefined): Json | undefined {
  return truthy(first) ? first : second;
}

/** `dict.get(key, default)`: the default only when the key is missing, not when the value is null. */
function get(object: JsonObject, key: string, fallback: Json): Json {
  return key in object ? (object[key] as Json) : fallback;
}

function partsOf(event: AdkEvent): JsonObject[] {
  const content = event.content;
  const parts = isObject(content) ? content.parts : undefined;
  return truthy(parts) && Array.isArray(parts) ? parts.filter(isObject) : [];
}

function* allParts(events: AdkEvent[]): Generator<JsonObject> {
  for (const event of events) yield* partsOf(event);
}

const callOf = (part: JsonObject): JsonObject => {
  const call = either(part.functionCall, part.function_call);
  return isObject(call) ? call : {};
};

const responseOf = (part: JsonObject): JsonObject => {
  const response = either(part.functionResponse, part.function_response);
  return isObject(response) ? response : {};
};

/** The last response of each tool the agent called in this turn, by tool name. */
export function toolResults(events: AdkEvent[]): Record<string, JsonObject> {
  const out: Record<string, JsonObject> = {};
  for (const part of allParts(events)) {
    const response = responseOf(part);
    if (truthy(response.name) && isObject(response.response)) {
      out[String(response.name)] = response.response;
    }
  }
  return out;
}

/** What became of the email after the user's answer, from the `send_application_email` result (not from the model's words). */
export type SendOutcome =
  | { status: "sent"; to: string | null }
  | { status: "failed"; why: string }
  | { status: "rejected" };

const SEND_FAILURES: Record<string, string> = {
  already_sent: "An application for this job was already sent.",
  send_failed: "The mail server did not accept the message.",
  unknown_draft: "The draft could not be found.",
  denied_by_harness: "The harness refused the send.",
};

/** The send's result in a turn's events, or null when the turn did not try to send. Fixed sentences only. */
export function sendOutcome(events: AdkEvent[]): SendOutcome | null {
  const result = toolResults(events).send_application_email;
  return result ? sendOutcomeOf(result) : null;
}

/** One `send_application_email` result (or the `send` the chat log keeps of it) as what the page shows. */
export function sendOutcomeOf(result: JsonObject): SendOutcome {
  if (result.sent === true) return { status: "sent", to: typeof result.to === "string" ? result.to : null };
  const code = typeof result.error === "string" ? result.error : "";
  return { status: "failed", why: SEND_FAILURES[code] ?? "The send did not go through." };
}

/**
 * What one streamed event says about progress: ["call", tool] when the agent starts a tool,
 * ["result", tool] when it finishes. Lets the page show which tool is running.
 */
export function stepsOf(event: AdkEvent): Step[] {
  const out: Step[] = [];
  for (const part of partsOf(event)) {
    const call = callOf(part);
    const response = responseOf(part);
    if (truthy(call.name)) out.push(["call", String(call.name)]);
    if (truthy(response.name)) out.push(["result", String(response.name)]);
  }
  return out;
}

export function lastText(events: AdkEvent[]): string {
  const texts: string[] = [];
  for (const part of allParts(events)) {
    if (truthy(part.text)) texts.push(String(part.text));
  }
  return texts.length ? (texts[texts.length - 1] as string) : "";
}

/** The approval request ADK raised, if the run paused for one. */
export function findConfirmation(events: AdkEvent[]): Confirmation | null {
  for (const part of allParts(events)) {
    const call = callOf(part);
    if (call.name === "adk_request_confirmation") {
      const args = isObject(call.args) && truthy(call.args) ? call.args : {};
      const found = either(args.toolConfirmation, args.tool_confirmation);
      const confirmation = isObject(found) ? found : {};
      const payload = isObject(confirmation.payload) && truthy(confirmation.payload) ? confirmation.payload : {};
      return { call_id: get(call, "id", null), approval_id: get(payload, "approval_id", null) };
    }
  }
  return null;
}

/**
 * The error code (for example PROHIBITED_CONTENT) when the turn ended on a model error and the
 * advisor said nothing; the backend has already run the message again a few times.
 */
export function modelError(events: AdkEvent[]): string | null {
  const last = events[events.length - 1];
  if (last !== undefined && truthy(last.errorCode) && !lastText(events)) return String(last.errorCode);
  return null;
}

/**
 * What the page needs from the advisor's events: its reply, the id of a report it just built, the
 * approval request if the Application agent paused the turn, the name of the job that application is
 * for, the model error code when it answered with nothing, and the next-step buttons it offered.
 */
export function advisorReply(events: AdkEvent[]): AdvisorReply {
  const results = toolResults(events);
  const from = (tool: string): JsonObject => results[tool] ?? {};
  return {
    error: modelError(events),
    text: lastText(events),
    report_id: get(from("score_jobs"), "report_id", null),
    confirmation: findConfirmation(events),
    apply_name: get(from("prepare_application"), "job", null),
    suggestions: get(from("suggest_next_steps"), "steps", []),
  };
}
