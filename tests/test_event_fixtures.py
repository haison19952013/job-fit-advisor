"""Contract fixtures between the Python client and the TypeScript port of its event parsing.

`src/frontend/client.py` (Streamlit) and `src/frontend-js/src/lib/events.ts` (Next.js) both turn the
advisor's ADK events into a reply. This file writes what the Python side makes of a set of event lists
to `tests/fixtures/events/*.json`; `src/frontend-js/tests/unit/events.test.ts` runs the TypeScript
port over the same files and must produce identical output.

Two kinds of events:
  - **captured**: a real run through the backend (`create_app`, the harness, a scripted model), so a
    change in the shape of ADK's events or of our tool results shows up here. Ids and times that change
    on every run are replaced by stable ones (`stabilise`) so the file only changes when the shape does.
  - **hand-written**: edge cases the real runs do not produce (snake_case keys, a null `steps`, ...).

In a normal run this test fails when a stored fixture no longer matches. After an intended change,
rewrite them with `UPDATE_EVENT_FIXTURES=1 uv run pytest tests/test_event_fixtures.py` and commit.
"""
# ruff: noqa: F811  (fixtures are imported and used as arguments)

import asyncio
import json
import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.backend.api import ai
from src.backend.app import create_app
from src.frontend.client import advisor_reply, last_text, steps_of, tool_results
from tests.test_ai_api import apply_env  # noqa: F401  (fixture)
from tests.test_application_e2e import JD_FILE
from tests.test_e2e_harness import ALICE, client, new_session  # noqa: F401  (client: fixture)

FIXTURES = Path(__file__).parent / "fixtures" / "events"
UPDATE = os.environ.get("UPDATE_EVENT_FIXTURES") == "1"

# ---- stable ids ------------------------------------------------------------------------------

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_HEX32 = re.compile(r"\b[0-9a-f]{32}\b")
_HEX64 = re.compile(r"\b[0-9a-f]{64}\b")
_ISO_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")


def stabilise(events, keep_times: bool = False):
    """The same events with every value that changes from run to run replaced by a numbered stand-in
    (the same id gets the same stand-in everywhere), so a captured fixture is reproducible.
    `keep_times` leaves ISO times alone (the caller has already made them stable and in order)."""
    seen: dict[str, str] = {}

    def stand_in(match: re.Match, shape: str) -> str:
        return seen.setdefault(match.group(0), shape.format(len(seen) + 1))

    def draft_ids(value, key=None):
        """A generated draft id (12 hex characters) has no pattern of its own in free text, so find
        it by its key. A short made-up value (a test's "d") is left alone: it is not volatile."""
        if isinstance(value, dict):
            for k, v in value.items():
                yield from draft_ids(v, k)
        elif isinstance(value, list):
            for v in value:
                yield from draft_ids(v)
        elif key == "draft_id" and isinstance(value, str) and re.fullmatch(r"[0-9a-f]{12}", value):
            yield value

    drafts = {d: f"draft{n:07d}" for n, d in enumerate(dict.fromkeys(draft_ids(events)), start=1)}

    def fix_text(text: str) -> str:
        for real, fake in drafts.items():
            text = text.replace(real, fake)
        if not keep_times:
            text = _ISO_TIME.sub("2026-01-01T00:00:00+00:00", text)
        text = _UUID.sub(lambda m: stand_in(m, "00000000-0000-4000-8000-{:012d}"), text)
        text = _HEX64.sub(lambda m: stand_in(m, "{:064d}"), text)
        return _HEX32.sub(lambda m: stand_in(m, "{:032d}"), text)

    def fix(value, key=None):
        if isinstance(value, dict):
            # ids are also used as keys (ADK's requestedToolConfirmations is keyed by call id)
            return {fix_text(k): fix(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [fix(v) for v in value]
        if key == "timestamp" and isinstance(value, float):
            return 1700000000.0
        return fix_text(value) if isinstance(value, str) else value

    return fix(events)


# ---- the fixture file ------------------------------------------------------------------------


def frames_of(events: list[dict]) -> str:
    """The turn as the backend streams it (`/ai/run/stream`), made by the backend's own function."""

    async def source():
        for event in events:
            yield event

    async def collect():
        return "".join([frame async for frame in ai._sse(source())])

    return asyncio.run(collect())


def document(name: str, events: list[dict]) -> dict:
    return {
        "name": name,
        "events": events,
        "sse": frames_of(events),
        "expected": {
            "advisor_reply": advisor_reply(events),
            "last_text": last_text(events),
            "tool_results": tool_results(events),
            "steps": [steps_of(event) for event in events],
        },
    }


def check(name: str, events: list[dict]) -> None:
    """Rewrite the fixture (with UPDATE_EVENT_FIXTURES=1) or require that it is still what the
    Python side makes of these events."""
    text = json.dumps(document(name, events), indent=2, ensure_ascii=False) + "\n"
    path = FIXTURES / f"{name}.json"
    if UPDATE:
        FIXTURES.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return
    assert path.exists(), f"missing fixture {path.name}; run with UPDATE_EVENT_FIXTURES=1"
    stored = path.read_text(encoding="utf-8")
    assert stored == text, f"{path.name} is stale; rerun with UPDATE_EVENT_FIXTURES=1 and review"


# ---- hand-written events ---------------------------------------------------------------------


def call(name, args=None, id="c1", key="functionCall"):
    return {"content": {"parts": [{key: {"name": name, "id": id, "args": args or {}}}]}}


def reply(name, response, key="functionResponse"):
    return {"content": {"parts": [{key: {"name": name, "response": response}}]}}


def said(text):
    return {"author": "advisor", "content": {"role": "model", "parts": [{"text": text}]}}


CONFIRMATION = {
    "toolConfirmation": {"payload": {"approval_id": "a1"}, "confirmed": None},
    "originalFunctionCall": {"name": "send_application_email"},
}

HAND = {
    "hand_plain_text_last_one_wins": [said("first"), said("second")],
    "hand_report_and_buttons": [
        call("score_jobs"),
        reply("score_jobs", {"report_id": "r" * 32, "ranking": []}),
        call("suggest_next_steps"),
        reply(
            "suggest_next_steps", {"steps": [{"label": "Research Acme", "query": "Research Acme"}]}
        ),
        said("Ranked: Acme first."),
    ],
    "hand_last_response_of_a_tool_wins": [
        reply("score_jobs", {"report_id": "old"}),
        reply("score_jobs", {"report_id": "new"}),
    ],
    "hand_snake_case_keys": [
        call("score_jobs", key="function_call"),
        reply("score_jobs", {"report_id": "s1"}, key="function_response"),
    ],
    "hand_empty_camel_key_falls_back_to_snake": [
        {"content": {"parts": [{"functionCall": {}, "function_call": {"name": "recall"}}]}},
    ],
    "hand_no_events": [],
    "hand_content_and_parts_missing_or_null": [{}, {"content": None}, {"content": {"parts": None}}],
    "hand_empty_text_is_skipped": [said("real"), said("")],
    "hand_a_response_that_is_not_an_object_is_ignored": [
        reply("score_jobs", "oops"),
        reply("recall", []),
    ],
    "hand_buttons_value_null_is_kept": [reply("suggest_next_steps", {"steps": None})],
    "hand_report_id_missing": [reply("score_jobs", {"ranking": []})],
    "hand_job_name_for_an_application": [
        reply("prepare_application", {"job": "Backend Engineer at Acme"}),
        call("adk_request_confirmation", CONFIRMATION, id="adk-1"),
    ],
    "hand_confirmation_snake_case": [
        call(
            "adk_request_confirmation",
            {"tool_confirmation": {"payload": {"approval_id": "a2"}}},
            id="adk-2",
            key="function_call",
        )
    ],
    "hand_confirmation_without_a_payload": [call("adk_request_confirmation", {}, id="adk-3")],
    "hand_model_error_and_no_words": [{"author": "advisor", "errorCode": "PROHIBITED_CONTENT"}],
    "hand_model_error_but_the_advisor_said_something": [
        said("partial"),
        {"author": "advisor", "errorCode": "MAX_TOKENS"},
    ],
    "hand_an_earlier_error_is_not_the_end": [{"errorCode": "X"}, call("list_my_files")],
    "hand_text_with_other_characters": [said('Zürich — 日本語 "quoted" \\ back')],
}


@pytest.mark.parametrize("name", sorted(HAND))
def test_hand_written_fixture_is_current(name):
    check(name, HAND[name])


# ---- captured from real runs -----------------------------------------------------------------


def test_captured_turn_with_allowed_and_denied_tool_calls(client):
    """The harness demo: one allowed call and two the harness refuses (a smuggled argument, a scope)."""
    turn = {"agent": "harness_demo", "session_id": new_session(client), "message": "go"}
    events = client.post("/ai/run", json=turn, headers=ALICE).json()
    assert any(
        part.get("functionResponse", {}).get("response", {}).get("error") == "denied_by_harness"
        for event in events
        for part in event.get("content", {}).get("parts", [])
    )
    check("captured_denied_tool_calls", stabilise(events))


def test_captured_approval_pause_and_the_answer(apply_env):
    """The Application agent pauses the turn for the user's approval; the answer resumes it."""
    make_app, _sent = apply_env
    with TestClient(create_app({"advisor": make_app()})) as backend:
        made = backend.post(
            "/ai/sessions", json={"agent": "advisor", "state": {"jd_file": JD_FILE}}, headers=ALICE
        )
        sid = made.json()["session_id"]
        turn = {"agent": "advisor", "session_id": sid, "message": "apply"}
        paused = backend.post("/ai/run", json=turn, headers=ALICE).json()
        request = advisor_reply(paused)["confirmation"]
        assert request is not None
        answer = {
            "agent": "advisor",
            "session_id": sid,
            "call_id": request["call_id"],
            "confirmed": True,
        }
        answered = backend.post("/ai/confirm", json=answer, headers=ALICE).json()
    check("captured_approval_pause", stabilise(paused))
    check("captured_approval_answered", stabilise(answered))


def test_every_fixture_file_has_a_test_that_makes_it():
    made = set(HAND) | {
        "captured_denied_tool_calls",
        "captured_approval_pause",
        "captured_approval_answered",
    }
    stored = {path.stem for path in FIXTURES.glob("*.json")}
    assert stored == made, f"orphan or missing fixture files: {sorted(stored ^ made)}"
