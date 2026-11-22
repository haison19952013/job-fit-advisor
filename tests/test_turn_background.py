"""A chat turn runs in the background: leaving the page does not stop it, a chat answers one turn at
a time, a stuck turn ends with an error, and an interrupted page can pick the answer up again.
"""
# ruff: noqa: F811  (the client fixture is imported and used as an argument)

import asyncio

import pytest
from fastapi import HTTPException
from google.genai import types

from src.backend.api import ai
from src.config import settings
from tests.test_e2e_harness import ALICE, BOB, client, new_session, run_turn, tool_responses  # noqa: F401


class SlowEvent:
    """Stands in for an ADK event: dumps to a small dict."""

    def __init__(self, text):
        self.text = text

    def model_dump(self, **_):
        return {"author": "advisor", "content": {"parts": [{"text": self.text}]}}


def fake_run(gate: asyncio.Event | None):
    """A run that says one thing, waits for `gate` (forever if it is None), then says another."""

    async def run_async(self, **_):
        yield SlowEvent("working")
        await (gate.wait() if gate else asyncio.Event().wait())
        yield SlowEvent("the answer")

    return run_async


def message() -> types.Content:
    return types.Content(role="user", parts=[types.Part(text="hi")])


def start(rt, sid="s" * 32):
    runner = next(iter(rt.runners.values()))
    return rt.start_turn(runner, "alice", sid, message())


def test_a_turn_goes_on_when_the_reader_goes_away(client, monkeypatch):
    rt = client.app.state.ai

    async def go():
        gate = asyncio.Event()
        monkeypatch.setattr(ai.Runner, "run_async", fake_run(gate))
        queue = start(rt)
        reader = asyncio.create_task(ai._all(ai.read(queue)))
        await asyncio.sleep(0.05)
        reader.cancel()  # the page went away: Starlette cancels the request that was reading
        assert rt.is_running("alice", "s" * 32)
        gate.set()
        await asyncio.wait_for(rt.active[("alice", "s" * 32)], 5)
        rest = [item async for item in ai.read(queue)]
        return rest

    rest = asyncio.run(go())
    assert [e["content"]["parts"][0]["text"] for e in rest][-1] == "the answer"  # it finished
    assert not rt.is_running("alice", "s" * 32)


def test_a_chat_answers_one_turn_at_a_time(client, monkeypatch):
    rt = client.app.state.ai

    async def go():
        monkeypatch.setattr(ai.Runner, "run_async", fake_run(None))
        start(rt)
        with pytest.raises(HTTPException) as busy:
            start(rt)
        other = start(rt, "t" * 32)  # another chat is not blocked
        assert other is not None
        for task in rt.active.values():
            task.cancel()
        return busy.value.status_code

    assert asyncio.run(go()) == 409


def test_a_turn_that_never_answers_ends_with_an_error_after_the_timeout(client, monkeypatch):
    rt = client.app.state.ai
    monkeypatch.setattr(settings, "turn_timeout_s", 0.1)

    async def go():
        monkeypatch.setattr(ai.Runner, "run_async", fake_run(None))
        queue = start(rt)
        with pytest.raises(TimeoutError):
            await ai._all(ai.read(queue))
        assert not rt.is_running("alice", "s" * 32)  # the chat can take a new message

    asyncio.run(go())


def test_the_latest_turn_can_be_read_back_after_it_finished(client):
    sid = new_session(client)
    assert run_turn(client, session_id=sid).status_code == 200
    got = client.get(f"/ai/sessions/{sid}", params={"agent": "harness_demo"}, headers=ALICE).json()
    assert got["running"] is False
    assert {"echoed": "hi"} in tool_responses(got["events"])  # the same events /ai/run returned


def test_reading_a_turn_back_is_for_its_owner_and_a_real_chat(client):
    sid = new_session(client)
    path = f"/ai/sessions/{sid}"
    assert client.get(path, params={"agent": "harness_demo"}, headers=BOB).status_code == 404
    assert client.get(path, params={"agent": "nope"}, headers=ALICE).status_code == 404
    assert (
        client.get("/ai/sessions/xyz", params={"agent": "harness_demo"}, headers=ALICE).status_code
        == 404
    )
    assert client.get(path, params={"agent": "harness_demo"}).status_code == 401


class Said:
    """An ADK event that dumps to the given dict."""

    def __init__(self, event: dict):
        self.event = event

    def model_dump(self, **_):
        return self.event


BLOCKED = {"author": "advisor", "errorCode": "PROHIBITED_CONTENT"}
SPOKE = {"author": "advisor", "content": {"parts": [{"text": "here is the answer"}]}}
CALLED = {"author": "advisor", "content": {"parts": [{"functionCall": {"name": "researcher"}}]}}


def scripted(attempts: list[list[dict]], seen: list):
    """A run that plays one list of events per call (the last list repeats), counting the calls."""

    async def run_async(self, **kwargs):
        seen.append(kwargs["new_message"])
        for event in attempts[min(len(seen), len(attempts)) - 1]:
            yield Said(event)

    return run_async


def drive(rt, monkeypatch, attempts, msg=None):
    seen: list = []
    monkeypatch.setattr(ai.Runner, "run_async", scripted(attempts, seen))

    async def go():
        runner = next(iter(rt.runners.values()))
        queue = rt.start_turn(runner, "alice", "s" * 32, msg or message())
        return [e async for e in ai.read(queue)]

    return asyncio.run(go()), seen


def test_a_blocked_answer_is_run_again_until_the_model_answers(client, monkeypatch):
    events, seen = drive(client.app.state.ai, monkeypatch, [[BLOCKED], [BLOCKED], [SPOKE]])
    assert len(seen) == 3
    assert events[-1] == SPOKE


def test_it_gives_up_after_the_configured_number_of_retries(client, monkeypatch):
    events, seen = drive(client.app.state.ai, monkeypatch, [[BLOCKED]])
    assert len(seen) == 1 + settings.limits.empty_turn_retries  # one try and the retries
    assert events[-1] == BLOCKED  # the client still gets the error, to show it


def test_a_turn_that_already_ran_a_tool_is_not_run_again(client, monkeypatch):
    _, seen = drive(client.app.state.ai, monkeypatch, [[CALLED, BLOCKED]])
    assert len(seen) == 1  # running it again would do the work twice


def test_an_approval_answer_is_never_sent_twice(client, monkeypatch):
    answer = ai._answer("call-1", True)
    _, seen = drive(client.app.state.ai, monkeypatch, [[BLOCKED]], answer)
    assert len(seen) == 1


def test_a_good_answer_is_not_run_again(client, monkeypatch):
    _, seen = drive(client.app.state.ai, monkeypatch, [[SPOKE]])
    assert len(seen) == 1
