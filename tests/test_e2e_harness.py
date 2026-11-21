"""Sprint 1 done-when: a dummy agent is denied at the right step when called through /run.

Uses the scripted FakeLlm (no API key). In one turn the "analyst" agent emits: a valid echo,
an echo with a smuggled extra argument, and send_application_email (a scope it does not hold).
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from google.adk.cli.fast_api import get_fast_api_app

from src.backend.api import approvals
from src.backend.api.middleware import ApiKeyAuthMiddleware
from src.backend.harness.users import UserStore
from src.config import settings
from tests.demo_agents.harness_demo.agent import harness

ALICE = {"X-API-Key": "alice-key"}
DEMO_AGENTS = str(Path(__file__).parent / "demo_agents")


@pytest.fixture
def client():
    # A backend that serves only the scripted demo app (it is test code, not part of production),
    # with the same auth middleware as src/backend/app.py.
    app = get_fast_api_app(agents_dir=DEMO_AGENTS, web=False, use_local_storage=False)
    app.include_router(approvals.router)
    app.add_middleware(ApiKeyAuthMiddleware, users=UserStore(settings.users_file).hash_map)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    with TestClient(app) as c:
        yield c


def run_turn(client, user="alice", key="alice-key", session="s1", body_user=None):
    client.post(
        f"/apps/harness_demo/users/{user}/sessions/{session}", json={}, headers={"X-API-Key": key}
    )
    return client.post(
        "/run",
        headers={"X-API-Key": key},
        json={
            "app_name": "harness_demo",
            "user_id": body_user or user,
            "session_id": session,
            "new_message": {"role": "user", "parts": [{"text": "go"}]},
        },
    )


def tool_responses(events):
    out = []
    for ev in events:
        for part in (ev.get("content") or {}).get("parts", []):
            if "functionResponse" in part:
                out.append(part["functionResponse"]["response"])
    return out


def test_agent_is_allowed_and_denied_at_the_right_step_through_run(client):
    before = len(harness.audit.rows())
    r = run_turn(client, session="e2e-1")
    assert r.status_code == 200

    responses = tool_responses(r.json())
    assert {"echoed": "hi"} in responses  # the allowed call ran
    denials = [x for x in responses if x.get("error") == "denied_by_harness"]
    assert {(d["step"], d["code"]) for d in denials} == {
        ("validate", "invalid_arguments"),  # the smuggled extra argument
        ("scopes", "missing_scope"),  # the analyst may not send email
    }

    new = harness.audit.rows()[before:]
    assert len(new) == 3  # exactly one audit row per call, allowed or denied
    by_step = {(x["decision"], x["step"], x["tool"]): x for x in new}
    allowed = by_step[("allow", "passed", "echo")]
    assert allowed["result_status"] == "ok" and allowed["latency_ms"] is not None
    assert ("deny", "validate", "echo") in by_step
    assert ("deny", "scopes", "send_application_email") in by_step
    assert all(x["user_id"] == "alice" and x["agent_id"] == "analyst" for x in new)


def test_denied_tool_never_executes(client, monkeypatch):
    import tests.demo_agents.harness_demo.tools as t

    sent = []
    monkeypatch.setattr(t, "send_application_email", lambda draft_id: sent.append(draft_id))
    run_turn(client, session="e2e-2")
    assert sent == []


# ---- auth middleware (harness step 2 for people; A13) -----------------------------------------


def test_requests_without_a_valid_key_are_refused(client):
    assert client.get("/approvals").status_code == 401
    assert client.get("/approvals", headers={"X-API-Key": "wrong"}).status_code == 401


def test_public_paths_need_no_key(client):
    assert client.get("/healthz").status_code == 200


def test_key_cannot_be_used_for_another_users_path(client):
    r = client.post("/apps/harness_demo/users/bob/sessions/x", json={}, headers=ALICE)
    assert r.status_code == 403


def test_key_cannot_be_used_for_another_users_body(client):
    client.post("/apps/harness_demo/users/alice/sessions/e2e-3", json={}, headers=ALICE)
    r = run_turn(client, session="e2e-3", body_user="bob")
    assert r.status_code == 403


def test_tool_calls_are_refused_when_the_session_user_does_not_match_the_key(client):
    # defense in depth: even if a request got past the middleware, harness step 2 checks the key
    # against the session's user_id. Simulate by calling the harness the way the plugin would.
    from src.backend.harness.context import user_context
    from src.backend.harness.core import ToolCall

    call = ToolCall("echo", {"text": "x"}, "analyst", "bad", "bob", "alice-key")
    with user_context("alice-key"):
        d = harness.check(call)
    assert not d.allowed and d.denial.step == "auth"
