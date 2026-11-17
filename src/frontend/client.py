"""Thin HTTP client: the frontend's only contact with the backend."""

import os
import uuid

import httpx

BASE_URL = os.environ.get("BACKEND_URL", "http://127.0.0.1:8000")
API_KEY = os.environ.get("API_KEY", "")  # the backend refuses requests without a valid key
USER_ID = os.environ.get("USER_ID", "demo-user")
APP_NAME = "job_fit"


class BackendClient:
    def __init__(
        self,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        api_key: str = API_KEY,
    ):
        self._http = httpx.Client(
            base_url=base_url,
            timeout=120,
            transport=transport,
            headers={"X-API-Key": api_key} if api_key else {},
        )

    def list_approvals(self, status: str = "pending") -> list[dict]:
        r = self._http.get("/approvals", params={"status": status})
        r.raise_for_status()
        return r.json()

    def create_approval(self, action: str, payload: dict) -> dict:
        r = self._http.post("/approvals", json={"action": action, "payload": payload})
        r.raise_for_status()
        return r.json()

    def decide(self, approval_id: str, decision: str) -> dict:
        r = self._http.post(f"/approvals/{approval_id}/decision", json={"decision": decision})
        r.raise_for_status()
        return r.json()

    def run(self, message: str, user_id: str = USER_ID) -> list[dict]:
        """Create a session, then call /run with a short trigger message."""
        sid = str(uuid.uuid4())
        self._http.post(
            f"/apps/{APP_NAME}/users/{user_id}/sessions/{sid}", json={}
        ).raise_for_status()
        r = self._http.post(
            "/run",
            json={
                "app_name": APP_NAME,
                "user_id": user_id,
                "session_id": sid,
                "new_message": {"role": "user", "parts": [{"text": message}]},
            },
        )
        r.raise_for_status()
        return r.json()
