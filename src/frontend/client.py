"""Thin HTTP client: the frontend's only contact with the backend."""

import json
import os
import uuid

import httpx

BASE_URL = os.environ.get("BACKEND_URL", "http://127.0.0.1:8000")
API_KEY = os.environ.get("API_KEY", "")  # the backend refuses requests without a valid key
USER_ID = os.environ.get("USER_ID", "demo-user")
CHAT_APP, APPLY_APP = "advisor", "application"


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


class BackendClient:
    def __init__(
        self,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        api_key: str = API_KEY,
        user_id: str = USER_ID,
    ):
        self.user_id = user_id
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

    def _session_and_run(
        self, app: str, state: dict, message: str, on_event=None
    ) -> tuple[str, list[dict]]:
        sid = uuid.uuid4().hex
        self._http.post(
            f"/apps/{app}/users/{self.user_id}/sessions", json={"session_id": sid, "state": state}
        ).raise_for_status()
        return sid, self._run(
            app, sid, {"role": "user", "parts": [{"text": message}]}, on_event=on_event
        )

    def _run(self, app: str, session_id: str, new_message: dict, on_event=None) -> list[dict]:
        """Run one turn. With `on_event`, the events are streamed (/run_sse) and handed to it as
        they happen, so the page can show which tool is running; without it, one /run call."""
        body = {
            "app_name": app,
            "user_id": self.user_id,
            "session_id": session_id,
            "new_message": new_message,
        }
        if on_event is None:
            r = self._http.post("/run", json=body)
            r.raise_for_status()
            return r.json()
        events = []
        with self._http.stream("POST", "/run_sse", json={**body, "streaming": False}) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if line.startswith("data:"):
                    event = json.loads(line[5:])
                    events.append(event)
                    on_event(event)
        return events

    # ---- chat ----------------------------------------------------------------------------------

    def new_chat(self) -> str:
        """Start a chat session with the advisor. Returns the session id."""
        sid = uuid.uuid4().hex
        self._http.post(
            f"/apps/{CHAT_APP}/users/{self.user_id}/sessions", json={"session_id": sid, "state": {}}
        ).raise_for_status()
        return sid

    def chat_turn(self, session_id: str, text: str, on_event=None) -> dict:
        """Send one chat message. Returns {"text", "report_id", "apply_jd", "apply_name"}: the advisor's reply,
        the id of a report it just built (to show under the reply), and the job file it prepared an
        application for (the page then starts the Application agent for it)."""
        events = self._run(
            CHAT_APP, session_id, {"role": "user", "parts": [{"text": text}]}, on_event=on_event
        )
        results = tool_results(events)
        prepared = results.get("prepare_application", {})
        return {
            "text": last_text(events),
            "report_id": results.get("score_jobs", {}).get("report_id"),
            "apply_jd": prepared.get("jd_file") if prepared.get("ready") else None,
            "apply_name": prepared.get("job"),
        }

    def get_report(self, report_id: str) -> str:
        r = self._http.get(f"/reports/{report_id}")
        r.raise_for_status()
        return r.text

    # ---- applying (the only step that acts, and it waits for the user) -------------------------

    def start_apply(self, jd_file: str, on_event=None) -> dict:
        """Let the Application agent draft and try to send. Returns {"session_id", "text",
        "confirmation"}: a confirmation means it is waiting for the user's yes or no."""
        sid, events = self._session_and_run(
            APPLY_APP, {"jd_file": jd_file}, "apply to this job", on_event=on_event
        )
        return {
            "session_id": sid,
            "text": last_text(events),
            "confirmation": find_confirmation(events),
        }

    def answer_approval(self, session_id: str, call_id: str, confirmed: bool) -> str:
        part = {
            "functionResponse": {
                "name": "adk_request_confirmation",
                "id": call_id,
                "response": {"confirmed": confirmed},
            }
        }
        events = self._run(APPLY_APP, session_id, {"role": "user", "parts": [part]})
        return last_text(events)

    def list_approvals(self) -> list[dict]:
        r = self._http.get("/approvals")
        r.raise_for_status()
        return r.json()
