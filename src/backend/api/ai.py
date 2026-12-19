"""The AI routes: start a chat, run one turn, answer an approval request.

This is the whole path from an HTTP request to an agent run, written out here instead of hidden in
ADK's server. What it does, in order:
  1. who is calling: the user comes from the X-API-Key (`current_user()`), never from the request;
  2. which agent: only the apps this server was built with (an allow-list; anything else is 404);
  3. which chat: the session must exist and belong to that user (the session store is keyed by
     user, so another user's session id is simply "not found");
  4. run: ADK's `Runner` with an explicit `RunConfig` (the call budget is set here, see settings);
  5. answer: the events exactly as ADK serialises them (camelCase, no nulls).
The harness is not here: it is a plugin on each `App`, so it checks every tool call whoever starts
the run. Events are returned as they are, with no secret removal, because no tool in this project
passes credentials through events (ADK's server strips auth configs; we have none).

A turn runs as a background task, not inside the request: a client that goes away (the user
switched page) does not stop it, and its events are saved in the session as they happen. The
request only reads the task's events from a queue. `GET /ai/sessions/{id}` shows a turn that was
left running or has finished since. One turn per chat at a time (409), and `turn_timeout_s` bounds it.

Approving is the only place a client writes a function response, and only in `/ai/confirm`, built
here from three fields. `/ai/run` takes plain text, so a client cannot forge one through it.
"""

import asyncio
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from google.adk.agents.run_config import RunConfig
from google.adk.apps import App
from google.adk.runners import Runner
from google.adk.sessions.base_session_service import BaseSessionService, GetSessionConfig
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.backend.api.files import current_user
from src.backend.harness.context import current_trace_id
from src.backend.ops.tracing import end_turn, turn_span
from src.config import settings

log = logging.getLogger(__name__)
router = APIRouter(prefix="/ai", tags=["ai"])

_AGENT = r"^[a-z][a-z0-9_]{0,40}$"
_SESSION = r"^[0-9a-f]{32}$"
CONFIRMATION = "adk_request_confirmation"  # ADK's name for "the run is waiting for a yes or no"
# The only session state a client may set: which files a run is about. Anything else is refused,
# in particular ADK's `app:` and `user:` keys, which would be shared across sessions and users.
STATE_KEYS = {"jd_file", "cv_file", "jd_files"}
_FILE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}$")


class AIRuntime:
    """The served apps, one Runner each, over one shared session store."""

    def __init__(self, apps: dict[str, App], sessions: BaseSessionService):
        self.sessions = sessions
        self.runners = {
            name: Runner(app=app, session_service=sessions) for name, app in apps.items()
        }
        self.run_config = RunConfig(max_llm_calls=settings.max_llm_calls_per_turn)
        self.active: dict[tuple[str, str], asyncio.Task] = {}  # (user, chat) -> its running turn

    def runner(self, agent: str) -> Runner:
        if agent not in self.runners:
            raise HTTPException(404, "unknown agent")
        return self.runners[agent]

    async def open_session(self, agent: str, session_id: str) -> tuple[Runner, str]:
        """The runner and user for a turn in an existing chat of the caller's."""
        runner, user = self.runner(agent), current_user()
        session = await self.sessions.get_session(
            app_name=runner.app_name,
            user_id=user,
            session_id=session_id,
            config=GetSessionConfig(num_recent_events=0),
        )
        if session is None:
            raise HTTPException(404, "session not found")
        # Every audit row written during this run (also nested runs) names this chat as its trace.
        current_trace_id.set(session_id)
        return runner, user

    async def turn(
        self, runner: Runner, user: str, session_id: str, message: types.Content
    ) -> AsyncIterator[dict]:
        """Run one turn and yield each event as a JSON-ready dict."""
        async for event in runner.run_async(
            user_id=user, session_id=session_id, new_message=message, run_config=self.run_config
        ):
            yield event.model_dump(exclude_none=True, by_alias=True, mode="json")

    def is_running(self, user: str, session_id: str) -> bool:
        return (user, session_id) in self.active

    def start_turn(
        self, runner: Runner, user: str, session_id: str, message: types.Content
    ) -> asyncio.Queue:
        """Start the turn as a background task; its events (then DONE, or an exception) arrive on
        the returned queue. The task copies the current context, so it keeps the user key and the
        chat's trace id."""
        key = (user, session_id)
        if key in self.active:
            raise HTTPException(409, "this chat is still answering")
        queue: asyncio.Queue = asyncio.Queue()
        task = asyncio.create_task(self._drive(runner, user, session_id, message, queue))
        self.active[key] = task  # also keeps a reference, so the task is not garbage collected
        return queue

    async def _drive(self, runner, user, session_id, message, queue) -> None:
        typed = bool(message.parts[0].text)
        kind = "message" if typed else "approval_answer"
        with turn_span(session_id, runner.app_name, kind) as span:
            await self._drive_turn(runner, user, session_id, message, queue, typed, span)

    async def _drive_turn(self, runner, user, session_id, message, queue, typed, span) -> None:
        # Only a typed message is run again: an approval answer must not be sent twice.
        retries = settings.limits.empty_turn_retries if typed else 0
        outcome, failure, count = "ok", None, 0
        try:
            async with asyncio.timeout(settings.turn_timeout_s):  # all attempts together
                for attempt in range(retries + 1):
                    events = []
                    async for event in self.turn(runner, user, session_id, message):
                        events.append(event)
                        queue.put_nowait(event)
                    count = len(events)
                    code = empty_error(events)
                    span.set_attribute("chat.turn.attempts", attempt + 1)
                    if code is None:
                        outcome = "ok"
                        break
                    outcome = f"model_error:{code}"  # kept only if the last attempt is still empty
                    log.warning(
                        "chat %s: the model answered with nothing but %s (attempt %d of %d)",
                        session_id,
                        code,
                        attempt + 1,
                        retries + 1,
                    )
        except Exception as e:  # handed to the reader, who decides how to show it
            outcome = "timeout" if isinstance(e, TimeoutError) else "error"
            failure = e
            if isinstance(e, TimeoutError):
                log.error(
                    "a turn in chat %s ran past %s s and was stopped",
                    session_id,
                    settings.turn_timeout_s,
                )
            else:
                log.exception("a turn in chat %s failed", session_id)
            queue.put_nowait(e)
        finally:
            end_turn(span, outcome, failure, events=count)
            self.active.pop((user, session_id), None)  # before DONE: the next turn may start
            queue.put_nowait(DONE)

    async def last_turn(self, agent: str, session_id: str) -> dict:
        """What the chat's latest turn has produced so far: whether it is still running, and the
        events after the user's last message (as `/ai/run` returns them)."""
        runner, user = self.runner(agent), current_user()
        session = await self.sessions.get_session(
            app_name=runner.app_name, user_id=user, session_id=session_id
        )
        if session is None:
            raise HTTPException(404, "session not found")
        events = session.events
        start = max((i for i, e in enumerate(events) if e.author == "user"), default=-1) + 1
        return {
            "running": self.is_running(user, session_id),
            "events": [
                e.model_dump(exclude_none=True, by_alias=True, mode="json") for e in events[start:]
            ],
        }


DONE = object()  # end of a turn's queue


def empty_error(events: list[dict]) -> str | None:
    """The error code of a turn that said nothing: its last event is an error (ADK sets
    `errorCode`, for example PROHIBITED_CONTENT when the model's filter blocks a harmless
    request) and no event has text or a tool call. Only then is running the message again safe:
    nothing ran, so nothing is done twice."""
    if not events or not events[-1].get("errorCode"):
        return None
    for event in events:
        for part in (event.get("content") or {}).get("parts", []):
            if part.get("text") or part.get("functionCall"):
                return None
    return events[-1]["errorCode"]


async def read(queue: asyncio.Queue) -> AsyncIterator[dict]:
    """A turn's events as they come. A failure of the turn is raised here, in the reader."""
    while True:
        item = await queue.get()
        if item is DONE:
            return
        if isinstance(item, Exception):
            raise item
        yield item


def runtime(request: Request) -> AIRuntime:
    return request.app.state.ai


class NewSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent: str = Field(pattern=_AGENT)
    state: dict[str, str | list[str]] = Field(default_factory=dict)

    @field_validator("state")
    @classmethod
    def _only_file_names(cls, state: dict) -> dict:
        for key, value in state.items():
            names = value if isinstance(value, list) else [value]
            if (
                key not in STATE_KEYS
                or len(names) > settings.limits.max_state_files
                or not all(_FILE_NAME.fullmatch(n) for n in names)
            ):
                raise ValueError(f"state may only hold file names under {sorted(STATE_KEYS)}")
        return state


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent: str = Field(pattern=_AGENT)
    session_id: str = Field(pattern=_SESSION)
    message: str = Field(min_length=1, max_length=settings.limits.max_message_chars)


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent: str = Field(pattern=_AGENT)
    session_id: str = Field(pattern=_SESSION)
    call_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    confirmed: bool


def _text(message: str) -> types.Content:
    return types.Content(role="user", parts=[types.Part(text=message)])


def _answer(call_id: str, confirmed: bool) -> types.Content:
    response = types.FunctionResponse(
        id=call_id, name=CONFIRMATION, response={"confirmed": confirmed}
    )
    return types.Content(role="user", parts=[types.Part(function_response=response)])


async def _all(events: AsyncIterator[dict]) -> list[dict]:
    return [event async for event in events]


@router.post("/sessions")
async def new_session(body: NewSession, request: Request) -> dict:
    """Start a chat with an agent. The server picks the id."""
    rt = runtime(request)
    runner, user = rt.runner(body.agent), current_user()
    session = await rt.sessions.create_session(
        app_name=runner.app_name, user_id=user, session_id=uuid.uuid4().hex, state=body.state
    )
    return {"session_id": session.id}


@router.get("/sessions/{session_id}")
async def session_turn(session_id: str, agent: str, request: Request) -> dict:
    """The latest turn of a chat: `running`, and its events so far. A page that was interrupted
    (the user left it) asks this to pick the answer up again."""
    if not re.fullmatch(_SESSION, session_id) or not re.fullmatch(_AGENT, agent):
        raise HTTPException(404, "session not found")
    return await runtime(request).last_turn(agent, session_id)


@router.post("/run")
async def run(body: Turn, request: Request) -> list[dict]:
    """One turn, answered when it is finished."""
    rt = runtime(request)
    runner, user = await rt.open_session(body.agent, body.session_id)
    return await _all(read(rt.start_turn(runner, user, body.session_id, _text(body.message))))


@router.post("/run/stream")
async def run_stream(body: Turn, request: Request) -> StreamingResponse:
    """One turn, sent event by event (server-sent events) so the page can show progress."""
    rt = runtime(request)
    runner, user = await rt.open_session(body.agent, body.session_id)  # 404 before the stream
    events = read(rt.start_turn(runner, user, body.session_id, _text(body.message)))
    return StreamingResponse(_sse(events), media_type="text/event-stream")


@router.post("/confirm")
async def confirm(body: Confirm, request: Request) -> list[dict]:
    """Answer an approval request: the user's yes or no for the call the run is waiting on.
    Whether the send may really happen is still decided by the harness (an approval row bound
    to the exact content), not by this answer."""
    rt = runtime(request)
    runner, user = await rt.open_session(body.agent, body.session_id)
    answer = _answer(body.call_id, body.confirmed)
    try:
        return await _all(read(rt.start_turn(runner, user, body.session_id, answer)))
    except ValueError as e:  # ADK: no function call with that id in this session's history
        raise HTTPException(409, "no approval request with that id in this chat") from e


async def _sse(events: AsyncIterator[dict]) -> AsyncIterator[str]:
    try:
        async for event in events:
            yield f"data: {json.dumps(event)}\n\n"
    except Exception as e:  # the stream has started, so the status can no longer change
        log.exception("a streamed turn failed")
        yield f"data: {json.dumps({'error': type(e).__name__})}\n\n"
