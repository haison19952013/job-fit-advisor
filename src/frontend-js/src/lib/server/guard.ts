/**
 * The checks every route handler and the proxy run before anything reaches the backend. Pure
 * functions, so they are tested without a server.
 *
 * Why they exist: the server adds the API key to each backend call, so anything that can make this
 * server send a request acts as the user. Two ways a stranger could try: a web page in the user's
 * browser posting to 127.0.0.1 (CSRF), and a hostile domain re-pointed to 127.0.0.1 (DNS rebinding).
 */

export const SESSION_ID = /^[0-9a-f]{32}$/;
export const REPORT_ID = /^[0-9a-f]{32}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const CALL_ID = /^[A-Za-z0-9_-]{1,100}$/; // the backend's pattern for an approval id and an ADK call id

export const isCallId = (value: string) => CALL_ID.test(value);
export const isSessionId = (value: string) => SESSION_ID.test(value);
export const isReportId = (value: string) => REPORT_ID.test(value);
export const isNoteId = (value: string) => UUID.test(value);

const LOOPBACK_HOSTNAMES = new Set(["127.0.0.1", "localhost", "[::1]"]);

/** True when a `Host` header names this machine (any port). A rebinding attack arrives with its own domain. */
export function isLoopbackHost(host: string | null): boolean {
  if (!host) return false;
  const name = host.startsWith("[") ? host.slice(0, host.indexOf("]") + 1) : host.split(":")[0];
  return LOOPBACK_HOSTNAMES.has((name ?? "").toLowerCase());
}

/**
 * True for this machine, or for a host name this app was told it is served under (a tunnel's address;
 * `PUBLIC_HOSTS`, only accepted together with a login). Exact match on the name, any port: a rebinding
 * domain or a look-alike (`app.example.com.evil.test`) is refused.
 */
export function isAllowedHost(host: string | null, publicHosts: readonly string[]): boolean {
  if (isLoopbackHost(host)) return true;
  if (!host || publicHosts.length === 0) return false;
  return publicHosts.includes((host.split(":")[0] ?? "").toLowerCase());
}

export type Refusal = { ok: false; status: number; message: string };
export type Ok = { ok: true };

/**
 * A call that changes something (POST, DELETE) must come from this app's own page:
 * the Origin is this server's own host (or the browser says it is same-origin), and the request
 * carries a header a plain cross-site form cannot set, which also forces a CORS preflight that this
 * server never answers.
 */
export function checkStateChanging(headers: Headers): Ok | Refusal {
  const host = headers.get("host");
  const origin = headers.get("origin");
  const fetchSite = headers.get("sec-fetch-site");
  let sameOrigin = fetchSite === "same-origin";
  if (origin !== null) {
    try {
      sameOrigin = host !== null && new URL(origin).host === host;
    } catch {
      sameOrigin = false;
    }
  }
  if (!sameOrigin) return { ok: false, status: 403, message: "cross-site request refused" };
  if (headers.get("x-requested-with") !== "job-fit-web") {
    return { ok: false, status: 403, message: "missing request header" };
  }
  return { ok: true };
}

/** The extension of an upload we pass on: only the two types the backend accepts. */
export function uploadProblem(name: string, size: number, maxBytes: number): number | null {
  if (!/\.(pdf|txt)$/i.test(name)) return 415;
  if (size > maxBytes) return 413;
  if (size === 0) return 422;
  return null;
}

const OWN_CODES: Record<number, string> = {
  401: "The frontend's API key was rejected. Check USER_API_KEY.",
  404: "Not found.",
  409: "This chat is still answering, or the approval was already answered.",
  413: "That file is larger than the upload limit.",
  415: "Only .pdf and .txt files are accepted.",
  422: "The request was not accepted.",
  503: "That service is not running.",
};

/** What the browser is told about a backend failure: our own codes get their fixed text, anything else is generic. */
export function userMessage(status: number): string {
  return OWN_CODES[status] ?? "The backend failed this request. Please try again.";
}

/** The status the browser sees: one of ours as it is, anything else (a 500, a gateway error) as 502. */
export function publicStatus(status: number): number {
  return status in OWN_CODES ? status : 502;
}
