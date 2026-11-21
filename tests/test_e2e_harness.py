"""Sprint 1 done-when: a dummy agent is denied at the right step when called through /ai/run.

Uses the scripted FakeLlm (no API key). In one turn the "analyst" agent emits: a valid echo,
an echo with a smuggled extra argument, and send_application_email (a scope it does not hold).
"""

import pytest
from fastapi.testclient import TestClient

from src.backend.app import create_app
from tests.demo_agents.harness_demo.agent import app as demo_app
from tests.demo_agents.harness_demo.agent import harness

ALICE = {"X-API-Key": "alice-key"}
BOB = {"X-API-Key": "bob-key"}


@pytest.fixture
def client():
    # The real backend (routes, middleware, session store) serving only the scripted demo app,
    # which is test code and not part of production.
    with TestClient(create_app({"harness_demo": demo_app})) as c:
        yield c


def new_session(client, key="alice-key", agent="harness_demo") -> str:
    r = client.post("/ai/sessions", json={"agent": agent}, headers={"X-API-Key": key})
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def run_turn(client, key="alice-key", session_id=None):
    """Start a chat as the key's user (unless given one) and run the demo's one scripted turn."""
    return client.post(
        "/ai/run",
        headers={"X-API-Key": key},
        json={
            "agent": "harness_demo",
            "session_id": session_id or new_session(client, key),
            "message": "go",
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
    r = run_turn(client)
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
    run_turn(client)
    assert sent == []


# ---- auth middleware (harness step 2 for people; A13) -----------------------------------------


def test_requests_without_a_valid_key_are_refused(client):
    assert client.get("/approvals").status_code == 401
    assert client.get("/approvals", headers={"X-API-Key": "wrong"}).status_code == 401


def test_public_paths_need_no_key(client):
    assert client.get("/healthz").status_code == 200


def test_a_request_cannot_name_a_user(client):
    # the user is the key's user: a user_id field is not part of any route, so it is refused
    r = client.post("/ai/sessions", json={"agent": "harness_demo", "user_id": "bob"}, headers=ALICE)
    assert r.status_code == 422


def test_another_users_session_is_not_found(client):
    sid = new_session(client, "alice-key")
    r = run_turn(client, "bob-key", session_id=sid)
    assert r.status_code == 404


def test_tool_calls_are_refused_when_the_session_user_does_not_match_the_key(client):
    # defense in depth: even if a request got past the middleware, harness step 2 checks the key
    # against the session's user_id. Simulate by calling the harness the way the plugin would.
    from src.backend.harness.context import user_context
    from src.backend.harness.core import ToolCall

    call = ToolCall("echo", {"text": "x"}, "analyst", "bad", "bob", "alice-key")
    with user_context("alice-key"):
        d = harness.check(call)
    assert not d.allowed and d.denial.step == "auth"
