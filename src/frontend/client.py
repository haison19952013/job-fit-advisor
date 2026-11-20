"""Thin HTTP client: the frontend's only contact with the backend."""

import os
import re
import uuid

import httpx

BASE_URL = os.environ.get("BACKEND_URL", "http://127.0.0.1:8000")
API_KEY = os.environ.get("API_KEY", "")  # the backend refuses requests without a valid key
USER_ID = os.environ.get("USER_ID", "demo-user")
SCORE_APP, APPLY_APP = "job_fit", "job_apply"


def _parts(events: list[dict]):
    for ev in events:
        yield from (ev.get("content") or {}).get("parts", []) or []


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

    def upload(self, name: str, data: bytes, kind: str) -> str:
        r = self._http.post("/files", params={"kind": kind}, files={"file": (name, data)})
        r.raise_for_status()
        return r.json()["file_id"]

    def _session_and_run(self, app: str, state: dict, message: str) -> tuple[str, list[dict]]:
        sid = uuid.uuid4().hex
        self._http.post(
            f"/apps/{app}/users/{self.user_id}/sessions", json={"session_id": sid, "state": state}
        ).raise_for_status()
        return sid, self._run(app, sid, {"role": "user", "parts": [{"text": message}]})

    def _run(self, app: str, session_id: str, new_message: dict) -> list[dict]:
        r = self._http.post(
            "/run",
            json={
                "app_name": app,
                "user_id": self.user_id,
                "session_id": session_id,
                "new_message": new_message,
            },
        )
        r.raise_for_status()
        return r.json()

    def score(self, cv_file: str, jd_files: list[str]) -> str:
        """Run the pipeline. Returns the answer text, "report_id: <id>" on success."""
        _, events = self._session_and_run(
            SCORE_APP, {"cv_file": cv_file, "jd_files": jd_files}, "score these jobs"
        )
        return last_text(events)

    def get_report(self, report_id: str) -> str:
        r = self._http.get(f"/reports/{report_id}")
        r.raise_for_status()
        return r.text

    # ---- applying (the only step that acts, and it waits for the user) -------------------------

    def start_apply(self, jd_file: str) -> dict:
        """Let the Application agent draft and try to send. Returns {"session_id", "text",
        "confirmation"}: a confirmation means it is waiting for the user's yes or no."""
        sid, events = self._session_and_run(APPLY_APP, {"jd_file": jd_file}, "apply to this job")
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


REPORT_ID = re.compile(r"report_id: ([0-9a-f]{32})")
