"""The backend's own API (src/backend/app.py, api/ai.py): only the routes we wrote exist, a chat
belongs to one user, chats and a pending approval survive a restart, and a turn has a call budget.
"""
# ruff: noqa: F811  (fixtures are imported and used as arguments)

import pytest
from fastapi.testclient import TestClient
from google.adk.apps import App

import src.backend.tools.application_tools as tools
from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.agents.advisor.builder import build_chat_agent
from src.backend.agents.job_application.builder import build_job_application
from src.backend.api import ai
from src.backend.app import create_app
from src.backend.harness.audit import AuditLog
from src.backend.harness.auth import Authenticator
from src.backend.harness.core import Harness
from src.backend.harness.policy import AGENT_SCOPES, CANDIDATE_SCOPES
from src.backend.harness.registry import ToolRegistry
from src.backend.schemas.contracts import AssessedScores, FitAssessment, JobSpec, Match
from src.backend.services.approvals import SqliteApprovalStore
from src.backend.services.fit_scoring import build_result
from src.backend.services.store import WorkStore, set_store
from src.backend.tools.chat_tools import register_chat_tools
from src.config import settings
from tests.test_application_e2e import APPLY, JD_FILE, JD_ID, Script, happy_steps
from tests.test_e2e_harness import ALICE, BOB, client, new_session  # noqa: F401  (client: fixture)

# ---- the route list ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/apps/harness_demo/users/alice/sessions/x/artifacts"),  # ADK's artifact upload
        ("GET", "/apps/harness_demo/users/alice/sessions/x/artifacts"),
        ("POST", "/apps/harness_demo/users/alice/sessions"),
        ("DELETE", "/apps/harness_demo/users/alice/sessions/x"),
        ("GET", "/list-apps"),
        ("POST", "/run"),
        ("POST", "/run_sse"),
    ],
)
def test_adk_server_routes_do_not_exist(client, method, path):
    assert client.request(method, path, headers=ALICE, json={}).status_code == 404


def test_every_ai_route_needs_a_key(client):
    for path in ("/ai/sessions", "/ai/run", "/ai/run/stream", "/ai/confirm"):
        assert client.post(path, json={}).status_code == 401


def test_an_unknown_agent_or_a_malformed_session_is_refused(client):
    assert client.post("/ai/sessions", json={"agent": "nope"}, headers=ALICE).status_code == 404
    bad = {"agent": "harness_demo", "session_id": "../x", "message": "hi"}
    assert client.post("/ai/run", json=bad, headers=ALICE).status_code == 422


def test_a_client_cannot_send_a_function_response_through_run(client):
    # /ai/run takes plain text only; the only way to answer an approval is /ai/confirm
    body = {"agent": "harness_demo", "session_id": new_session(client), "message": "x", "parts": []}
    assert client.post("/ai/run", json=body, headers=ALICE).status_code == 422


def test_a_session_of_another_user_is_not_found_on_every_route(client):
    sid = new_session(client, "alice-key")
    turn = {"agent": "harness_demo", "session_id": sid, "message": "go"}
    confirm = {"agent": "harness_demo", "session_id": sid, "call_id": "c1", "confirmed": True}
    assert client.post("/ai/run", json=turn, headers=BOB).status_code == 404
    assert client.post("/ai/run/stream", json=turn, headers=BOB).status_code == 404
    assert client.post("/ai/confirm", json=confirm, headers=BOB).status_code == 404


def test_the_stream_route_sends_the_same_events_as_run(client):
    sid = new_session(client)
    turn = {"agent": "harness_demo", "session_id": sid, "message": "go"}
    with client.stream("POST", "/ai/run/stream", json=turn, headers=ALICE) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        frames = [line for line in r.iter_lines() if line.startswith("data:")]
    assert len(frames) >= 3  # tool calls and answers, one frame each


@pytest.mark.parametrize(
    "state",
    [
        {"app:x": "1"},  # ADK shares app-level state across every user
        {"user:x": "1"},
        {"jd_file": "../../etc/passwd"},
        {"jd_file": "a" * 200},
        {"other": "x"},
        {"jd_files": ["a.txt"] * 21},
    ],
)
def test_a_client_can_set_only_file_names_as_session_state(client, state):
    body = {"agent": "harness_demo", "state": state}
    assert client.post("/ai/sessions", json=body, headers=ALICE).status_code == 422


def test_confirming_a_call_that_is_not_pending_changes_nothing(client):
    sid = new_session(client)
    body = {"agent": "harness_demo", "session_id": sid, "call_id": "nope", "confirmed": True}
    r = client.post("/ai/confirm", json=body, headers=ALICE)
    assert r.status_code == 409, r.text  # a clear refusal, not a 500; nothing runs


# ---- the call budget -----------------------------------------------------------------------


def test_a_turn_runs_with_the_configured_call_budget(client, monkeypatch):
    seen = []
    original = ai.Runner.run_async

    def spy(self, **kwargs):
        seen.append(kwargs["run_config"].max_llm_calls)
        return original(self, **kwargs)

    monkeypatch.setattr(ai.Runner, "run_async", spy)
    monkeypatch.setattr(settings, "max_llm_calls_per_turn", 7)
    with TestClient(
        create_app({"harness_demo": client.app.state.ai.runners["harness_demo"].app})
    ) as c:
        sid = new_session(c)
        body = {"agent": "harness_demo", "session_id": sid, "message": "go"}
        assert c.post("/ai/run", json=body, headers=ALICE).status_code == 200
    assert seen == [7]


# ---- a restart ------------------------------------------------------------------------------


def test_a_chat_survives_a_restart(client):
    sid = new_session(client)
    turn = {"agent": "harness_demo", "session_id": sid, "message": "go"}
    assert client.post("/ai/run", json=turn, headers=ALICE).status_code == 200
    demo = client.app.state.ai.runners["harness_demo"].app
    with TestClient(create_app({"harness_demo": demo})) as restarted:  # a new app, same sessions.db
        r = restarted.post("/ai/run", json=turn, headers=ALICE)
        assert r.status_code == 200, r.text
        assert (
            restarted.post(
                "/ai/run", json={**turn, "session_id": "0" * 32}, headers=ALICE
            ).status_code
            == 404
        )


@pytest.fixture
def apply_env(monkeypatch):
    """The Application agent for alice, a scored job, and a mail function that records sends."""
    store = WorkStore(":memory:")
    set_store(store)
    sent = []
    monkeypatch.setattr(tools, "send_email", lambda to, subject, body: sent.append(to) or "t")
    store.put_document("alice", JD_ID, "jd", f"Backend Engineer at Acme. Apply: {APPLY}", [])
    spec = JobSpec(company="Acme", title="Backend Engineer", must_have=["Java"], apply_email=APPLY)
    store.put_job("alice", JD_ID, spec)
    fit = FitAssessment(
        scores=AssessedScores(skills=80, education=None),
        matched=[Match(dimension="skills", cv_span="Java and Spring", jd_span="Backend Engineer")],
    )
    store.put_document("alice", "cv:c.txt", "cv", "Java and Spring developer", [])
    store.put_fit_result("alice", build_result("cv:c.txt", JD_ID, fit))

    class Alice:
        def lookup(self, api_key):
            return "alice" if api_key == "alice-key" else None

        def scopes_of(self, user_id):
            return CANDIDATE_SCOPES

    registry = ToolRegistry()
    register_chat_tools(registry)
    tools.register_application_tools(registry)
    harness = Harness(
        registry,
        Authenticator(AGENT_SCOPES, Alice()),
        AuditLog(":memory:"),
        approvals=SqliteApprovalStore(":memory:"),
    )

    def make_app() -> App:
        # the Advisor (scripted: it just calls its sub-agent) with the Application agent under it
        advisor = build_chat_agent(
            Script(steps=[("job_application", {"request": "apply"})]),
            lambda: None,
            [build_job_application(Script(steps=happy_steps()))],
        )
        return App(name="advisor", root_agent=advisor, plugins=[HarnessPlugin(harness)])

    yield make_app, sent
    set_store(None)


def test_an_approval_waiting_before_a_restart_can_be_answered_after_it(apply_env):
    make_app, sent = apply_env
    with TestClient(create_app({"advisor": make_app()})) as before:
        made = before.post(
            "/ai/sessions",
            json={"agent": "advisor", "state": {"jd_file": JD_FILE}},
            headers=ALICE,
        )
        sid = made.json()["session_id"]
        turn = {"agent": "advisor", "session_id": sid, "message": "apply"}
        events = before.post("/ai/run", json=turn, headers=ALICE).json()
    calls = [
        p["functionCall"]
        for e in events
        for p in e.get("content", {}).get("parts", [])
        if p.get("functionCall", {}).get("name") == ai.CONFIRMATION
    ]
    assert len(calls) == 1 and sent == []  # paused: nothing sent yet
    # the backend restarts here: a new app and a new Runner, only sessions.db is carried over
    with TestClient(create_app({"advisor": make_app()})) as after:
        answer = {
            "agent": "advisor",
            "session_id": sid,
            "call_id": calls[0]["id"],
            "confirmed": True,
        }
        r = after.post("/ai/confirm", json=answer, headers=ALICE)
        assert r.status_code == 200, r.text
    assert sent == [APPLY]  # sent once, to the address from the posting, after the answer
