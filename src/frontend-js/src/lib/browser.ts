/**
 * Calls the page itself makes to this app's own routes (never to the backend: the key lives on the
 * server). Every call that changes something carries `X-Requested-With`, which the server requires:
 * a page on another site cannot send it without a cross-site preflight that this app never answers.
 */

export const REQUESTED_WITH = { "X-Requested-With": "job-fit-web" } as const;

export type Outcome = { ok: true } | { ok: false; message: string };

const FALLBACK = "Something went wrong. Please try again.";

async function messageOf(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (typeof body === "object" && body !== null && "error" in body && typeof body.error === "string") {
      return body.error;
    }
  } catch {
    // not JSON: use the fixed sentence
  }
  return FALLBACK;
}

/** Delete one long-term note. */
export async function deleteNote(id: string): Promise<Outcome> {
  try {
    const response = await fetch(`/api/memory/${encodeURIComponent(id)}`, { method: "DELETE", headers: REQUESTED_WITH });
    return response.ok ? { ok: true } : { ok: false, message: await messageOf(response) };
  } catch {
    return { ok: false, message: "The server could not be reached." };
  }
}
