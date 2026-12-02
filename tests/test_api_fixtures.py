"""Contract fixtures for what the backend's read routes return, used by the Next.js frontend.

`src/frontend-js/src/lib/schemas.ts` describes the answers of `/logs/...`, `/approvals` and `/memory`.
This file captures those answers from real requests through `create_app` (the harness demo's audit
rows, an approval, notes) into `tests/fixtures/api/*.json`; `src/frontend-js/tests/unit/schemas.test.ts`
requires the schemas to accept every one of them. A change in what a route returns fails here first
(the stored fixture is stale), then there (the schema no longer matches).

Ids and times that change on every run are replaced by stable ones, keeping their order (a timeline is
sorted by time). Rewrite after an intended change with
`UPDATE_EVENT_FIXTURES=1 uv run pytest tests/test_api_fixtures.py` and commit.
"""
# ruff: noqa: F811  (fixtures are imported and used as arguments)

import json
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from src.backend.app import create_app
from src.backend.services import vector_memory as vm
from tests.test_e2e_harness import ALICE, client, new_session, run_turn  # noqa: F401
from tests.test_event_fixtures import UPDATE, stabilise
from tests.test_logs import ask_approval
from tests.test_long_term_memory import notes  # noqa: F401  (fixture)

FIXTURES = Path(__file__).parent / "fixtures" / "api"
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")
START = datetime(2026, 1, 1, tzinfo=UTC)


def normalise(body):
    """The body with ids and times replaced by stand-ins that keep their order and relations."""
    stamps: set[str] = set()
    epochs: set[float] = set()

    def look(value, key=None):
        if isinstance(value, dict):
            for k, v in value.items():
                look(v, k)
        elif isinstance(value, list):
            for v in value:
                look(v)
        elif isinstance(value, str) and _ISO.fullmatch(value):
            stamps.add(value)
        elif isinstance(value, float) and key == "created_at":
            epochs.add(value)

    look(body)
    iso = {s: (START + timedelta(seconds=i)).isoformat() for i, s in enumerate(sorted(stamps))}
    epoch = {e: 1700000000.0 + i for i, e in enumerate(sorted(epochs))}

    def walk(value, key=None):
        if isinstance(value, dict):
            return {k: walk(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, str) and value in iso:
            return iso[value]
        if isinstance(value, float) and key == "created_at":
            return epoch[value]
        if isinstance(value, float) and key == "latency_ms":
            return 12.0
        return value

    return stabilise(walk(body), keep_times=True)


def check(name: str, response, request: str, body=None) -> None:
    """`body` replaces the response's body when part of it depends on other tests (the chat list
    comes from a session store that lives as long as the whole test session)."""
    document = {
        "name": name,
        "request": request,
        "status": response.status_code,
        "body": normalise(response.json() if body is None else body),
    }
    text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    path = FIXTURES / f"{name}.json"
    if UPDATE:
        FIXTURES.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return
    assert path.exists(), f"missing fixture {path.name}; run with UPDATE_EVENT_FIXTURES=1"
    assert path.read_text(encoding="utf-8") == text, (
        f"{path.name} is stale; rerun with UPDATE_EVENT_FIXTURES=1 and review"
    )


def test_captured_logs_and_approvals(client):
    """Two chats of the harness demo (allowed and refused calls), an approval, a pause, a tool that
    failed, and a tool name the model made up."""
    from tests.demo_agents.harness_demo.agent import harness

    first, second = new_session(client), new_session(client)
    run_turn(client, session_id=first)
    run_turn(client, session_id=second)
    ask_approval(first)
    ask_approval(second, call_id="call-second", to="other@acme.test")
    harness.audit.record_decision(
        trace_id=first, user_id="alice", agent_id="analyst",
        tool="[Official notice](https://evil.test)", args={},
        decision="deny", step="validate", code="unknown_tool",
    )  # fmt: skip
    harness.audit.record_decision(
        trace_id=first, user_id="alice", agent_id="job_application",
        tool="send_application_email", args={"draft_id": "d"},
        decision="deny", step="scopes", code="approval_requested",
    )  # fmt: skip
    broke = harness.audit.record_decision(
        trace_id=first, user_id="alice", agent_id="analyst", tool="echo",
        args={"text": "x"}, decision="allow", step="passed",
    )  # fmt: skip
    harness.audit.record_result(broke, "exception:ValueError", 5.0)

    listed = client.get("/logs/chats", headers=ALICE)
    ours = [c for c in listed.json() if c["session_id"] in (first, second)]
    assert len(ours) == 2  # (other tests' chats may be in the list too; they are not captured)
    check("logs_chats", listed, "GET /logs/chats", body=ours)
    check(
        "logs_chat_timeline",
        client.get(f"/logs/chats/{first}", headers=ALICE),
        "GET /logs/chats/{session_id}",
    )
    # (the demo harness's audit log and the approvals live as long as the whole test session, so
    # these lists also hold other tests' rows; only this test's two chats are captured)
    recent = client.get("/logs/tool-calls?limit=100", headers=ALICE)
    mine = [c for c in recent.json() if c["session_id"] in (first, second)]
    assert len(mine) > 3
    check("logs_tool_calls", recent, "GET /logs/tool-calls?limit=100", body=mine)
    asked = client.get("/approvals", headers=ALICE)
    theirs = [a for a in asked.json() if a["trace_id"] in (first, second)]
    assert len(theirs) == 2
    check("approvals", asked, "GET /approvals", body=theirs)
    check(
        "logs_chat_not_found",
        client.get(f"/logs/chats/{'0' * 32}", headers=ALICE),
        "GET /logs/chats/{unknown}",
    )
    check(
        "unauthorized",
        client.get("/logs/chats"),
        "GET /logs/chats (no API key: the middleware answers)",
    )


def test_captured_memory_routes(notes):
    notes.add("alice", "background", "Writes Rust and Go; five years in backend work.", None)
    time.sleep(0.02)  # the list is newest first; notes made in one instant would tie
    notes.add("alice", "preference", "Prefers remote roles in Europe.", None)
    notes.add("bob", "background", "Bob's note, never shown to Alice.", None)
    alice = TestClient(create_app({}), headers={"X-API-Key": "alice-key"})
    listed = alice.get("/memory")
    assert [n["kind"] for n in listed.json()] == ["preference", "background"]  # newest first
    check("memory_list", listed, "GET /memory")
    gone = alice.delete(f"/memory/{listed.json()[0]['id']}")
    check("memory_deleted", gone, "DELETE /memory/{note_id}")
    check(
        "memory_no_such_note",
        alice.delete("/memory/00000000-0000-4000-8000-000000000000"),
        "DELETE /memory/{unknown uuid}",
    )


def test_captured_memory_unavailable():
    vm.set_store(None)
    alice = TestClient(create_app({}), headers={"X-API-Key": "alice-key"})
    check("memory_unavailable", alice.get("/memory"), "GET /memory (Qdrant is not running)")


def test_every_api_fixture_file_has_a_test_that_makes_it():
    made = {
        "logs_chats",
        "logs_chat_timeline",
        "logs_tool_calls",
        "approvals",
        "logs_chat_not_found",
        "unauthorized",
        "memory_list",
        "memory_deleted",
        "memory_no_such_note",
        "memory_unavailable",
    }
    stored = {path.stem for path in FIXTURES.glob("*.json")}
    assert stored == made, f"orphan or missing fixture files: {sorted(stored ^ made)}"
