"""Thin HTTP client: the frontend's only contact with the backend."""

import json
import os

import httpx

BASE_URL = os.environ.get("BACKEND_URL", "http://127.0.0.1:8000")
API_KEY = os.environ.get("USER_API_KEY", "")  # the backend refuses requests without a valid key
CHAT_AGENT = "advisor"  # the `agent` field of the /ai routes (the Advisor runs every other agent)


def _parts(events: list[dict]):
    for ev in events:
        yield from (ev.get("content") or {}).get("parts", []) or []


def tool_results(events: list[dict]) -> dict[str, dict]:
    """The last response of each tool the agent called in this turn, by tool name."""
    out = {}
    for part in _parts(events):
        response = part.get("functionResponse") or part.get("function_response") or {}
        if response.get("name") and isinstance(response.get("response"), dict):
            out[response["name"]] = response["response"]
    return out


def steps_of(event: dict) -> list[tuple[str, str]]:
    """What one streamed event says about progress: ("call", tool) when the agent starts a tool,
    ("result", tool) when it finishes. Lets the page show which tool is running."""
    out = []
    for part in (event.get("content") or {}).get("parts", []) or []:
        call = part.get("functionCall") or part.get("function_call")
        response = part.get("functionResponse") or part.get("function_response")
        if call and call.get("name"):
            out.append(("call", call["name"]))
        if response and response.get("name"):
            out.append(("result", response["name"]))
    return out


def last_text(events: list[dict]) -> str:
    texts = [p["text"] for p in _parts(events) if p.get("text")]
    return texts[-1] if texts else ""


def find_confirmation(events: list[dict]) -> dict | None:
    """The approval request ADK raised, if the run paused for one: {"call_id", "approval_id"}."""
    for part in _parts(events):
        call = part.get("functionCall") or part.get("function_call") or {}
        if call.get("name") == "adk_request_confirmation":
            args = call.get("args") or {}
            confirmation = args.get("toolConfirmation") or args.get("tool_confirmation") or {}
            return {
                "call_id": call["id"],
                "approval_id": (confirmation.get("payload") or {}).get("approval_id"),
            }
    return None


def model_error(events: list[dict]) -> str | None:
    """The error code (for example PROHIBITED_CONTENT) when the turn ended on a model error and
    the advisor said nothing; the backend has already run the message again a few times."""
    if events and events[-1].get("errorCode") and not last_text(events):
        return events[-1]["errorCode"]
    return None


def advisor_reply(events: list[dict]) -> dict:
    """What the page needs from the advisor's events: {"text", "report_id", "confirmation",
    "apply_name", "error", "suggestions"}: its reply, the id of a report it just built (shown under the reply), the
    approval request if the Application agent paused the turn to ask the user to approve its draft
    (see `find_confirmation`), the name of the job that application is for, and the model error
    code when it answered with nothing."""
    results = tool_results(events)
    return {
        "error": model_error(events),
        "text": last_text(events),
        "report_id": results.get("score_jobs", {}).get("report_id"),
        "confirmation": find_confirmation(events),
        "apply_name": results.get("prepare_application", {}).get("job"),
        "suggestions": results.get("suggest_next_steps", {}).get("steps", []),
    }


class BackendClient:
    def __init__(
        self,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        api_key: str = API_KEY,
    ):
        # No user id is sent anywhere: the backend knows the user from the API key.
        self._http = httpx.Client(
            base_url=base_url,
            timeout=300,
            transport=transport,
            headers={"X-API-Key": api_key} if api_key else {},
        )

    # ---- files, scoring, reports ---------------------------------------------------------------

    def upload(self, name: str, data: bytes, kind: str, chat: str = "") -> str:
        """Upload a CV or JD; `chat` is the chat session it is attached to (the advisor sees it
        only there)."""
        r = self._http.post(
            "/files", params={"kind": kind, "chat": chat}, files={"file": (name, data)}
        )
        r.raise_for_status()
        return r.json()["file_id"]

    def _new_session(self, agent: str, state: dict) -> str:
        r = self._http.post("/ai/sessions", json={"agent": agent, "state": state})
        r.raise_for_status()
        return r.json()["session_id"]

    def _run(self, agent: str, session_id: str, message: str, on_event=None) -> list[dict]:
        """Run one turn. With `on_event`, the events are streamed (/ai/run/stream) and handed to
        it as they happen, so the page can show which tool is running; without it, one /ai/run."""
        body = {"agent": agent, "session_id": session_id, "message": message}
        if on_event is None:
            r = self._http.post("/ai/run", json=body)
            r.raise_for_status()
            return r.json()
        events = []
        with self._http.stream("POST", "/ai/run/stream", json=body) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if line.startswith("data:"):
                    event = json.loads(line[5:])
                    if "error" in event:  # the backend failed after the stream had started
                        raise RuntimeError(f"the backend failed this turn ({event['error']})")
                    events.append(event)
                    on_event(event)
        return events

    # ---- chat ----------------------------------------------------------------------------------

    def new_chat(self) -> str:
        """Start a chat session with the advisor. Returns the session id."""
        return self._new_session(CHAT_AGENT, {})

    def chat_turn(self, session_id: str, text: str, on_event=None) -> dict:
        """Send one chat message and wait for the reply (see `advisor_reply`)."""
        return advisor_reply(self._run(CHAT_AGENT, session_id, text, on_event=on_event))

    def last_turn(self, session_id: str) -> dict:
        """The chat's latest turn, for a page that was interrupted while it waited: {"running",
        "reply"}. The backend goes on with a turn when the page goes away; `reply` is built from
        the events saved so far (its text is empty if the turn ended without answering)."""
        r = self._http.get(f"/ai/sessions/{session_id}", params={"agent": CHAT_AGENT})
        r.raise_for_status()
        body = r.json()
        return {"running": body["running"], "reply": advisor_reply(body["events"])}

    def get_report(self, report_id: str) -> str:
        r = self._http.get(f"/reports/{report_id}")
        r.raise_for_status()
        return r.text

    # ---- applying (the only step that acts, and it waits for the user) -------------------------

    def answer_approval(self, session_id: str, call_id: str, confirmed: bool) -> str:
        """The user's yes or no to the approval request in this chat. The paused turn resumes and
        the Advisor's reply (what was sent, or that it was rejected) is returned."""
        r = self._http.post(
            "/ai/confirm",
            json={
                "agent": CHAT_AGENT,
                "session_id": session_id,
                "call_id": call_id,
                "confirmed": confirmed,
            },
        )
        r.raise_for_status()
        return last_text(r.json())

    def list_approvals(self) -> list[dict]:
        r = self._http.get("/approvals")
        r.raise_for_status()
        return r.json()

    # ---- long-term memory: the notes the advisor saved about you -----------------------------------

    def list_notes(self) -> list[dict]:
        r = self._http.get("/memory")
        r.raise_for_status()
        return r.json()

    def delete_note(self, note_id: str) -> None:
        self._http.delete(f"/memory/{note_id}").raise_for_status()

    # ---- logs (read only: what was said and what the harness decided) ---------------------------

    def list_chats(self) -> list[dict]:
        r = self._http.get("/logs/chats")
        r.raise_for_status()
        return r.json()

    def chat_log(self, session_id: str) -> dict:
        r = self._http.get(f"/logs/chats/{session_id}")
        r.raise_for_status()
        return r.json()

    def chat_messages(self, session_id: str) -> list[dict]:
        """What was said in a chat, to show it again: [{"role", "text"}] (text only; reports and
        tool output are not kept in this view)."""
        timeline = self.chat_log(session_id)["timeline"]
        return [
            {"role": i["role"], "text": i["text"]} for i in timeline if i.get("kind") == "message"
        ]

    def recent_tool_calls(self, limit: int = 100) -> list[dict]:
        r = self._http.get("/logs/tool-calls", params={"limit": limit})
        r.raise_for_status()
        return r.json()
