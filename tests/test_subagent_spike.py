"""Spike (experiment branch): an orchestrator with `sub_agents` in `mode="single_turn"`, scripted models.

Questions this answers against ADK 2.14.1, with no LLM and no harness, so only ADK is under test:
(a) a plugin sees the child's inner tool calls under the CHILD's agent name;
(b) the child's model request holds no earlier user chat text (`include_contents="none"`), also on
    the turn after a confirmation resume;
(c) a confirmation pause in the child resumes in the same session and the tool then runs;
(d) the parent replies after the child returns;
(e) the call cap is shared (a low `max_llm_calls` stops parent plus children together).
"""

import asyncio
import functools
import uuid

import pytest
from google.adk.agents import LlmAgent
from google.adk.agents.run_config import RunConfig
from google.adk.apps import App
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools import FunctionTool
from google.genai import types


def aio(fn):
    """Run an async test body (the project has no pytest-asyncio; other tests use asyncio.run)."""

    @functools.wraps(fn)
    def wrapper():
        return asyncio.run(fn())

    return wrapper


SECRET = "MY-CV-SECRET-7731"
CONFIRMATION = "adk_request_confirmation"
SENT: list[str] = []
APPLICANT_MODE = "single_turn"


def _call(name: str, args: dict) -> types.Part:
    return types.Part(function_call=types.FunctionCall(name=name, args=args))


def _texts(llm_request) -> str:
    return " | ".join(
        p.text for c in llm_request.contents for p in (c.parts or []) if getattr(p, "text", None)
    )


def _responses(llm_request) -> list[str]:
    return [
        p.function_response.name
        for c in llm_request.contents
        for p in (c.parts or [])
        if p.function_response
    ]


class Orchestrator(BaseLlm):
    """research -> apply -> say done. Counts steps by the function responses it has seen."""

    model: str = "fake-orchestrator"

    async def generate_content_async(self, llm_request, stream=False):
        seen = _responses(llm_request)
        if "researcher" not in seen:
            part = _call("researcher", {"request": "Northwind Robotics"})
        elif "applicant" not in seen:
            part = _call("applicant", {"request": "job1"})
        else:
            part = types.Part(text="all done")
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


SEEN_BY_CHILD: dict[str, list[str]] = {"researcher": [], "applicant": []}


class Researcher(BaseLlm):
    model: str = "fake-researcher"

    async def generate_content_async(self, llm_request, stream=False):
        SEEN_BY_CHILD["researcher"].append(_texts(llm_request))
        if "lookup" in _responses(llm_request):
            part = types.Part(text="Founded 2016.")
        else:
            part = _call("lookup", {"name": "Northwind"})
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


class Applicant(BaseLlm):
    model: str = "fake-applicant"

    async def generate_content_async(self, llm_request, stream=False):
        SEEN_BY_CHILD["applicant"].append(_texts(llm_request))
        if "send_email" in _responses(llm_request):
            part = (
                _call("finish_task", {"result": "sent"})
                if APPLICANT_MODE == "task"
                else types.Part(text="sent")
            )
        else:
            part = _call("send_email", {"draft": "d1"})
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


def lookup(name: str) -> dict:
    """Look a company up."""
    return {"company": name, "founded": 2016}


def send_email(draft: str) -> dict:
    """Send the draft (needs the user's yes)."""
    SENT.append(draft)
    return {"sent": draft}


class Recorder(BasePlugin):
    """Stands in for the harness plugin: records (agent_name, tool) for every tool call."""

    def __init__(self):
        super().__init__(name="recorder")
        self.calls: list[tuple[str, str]] = []

    async def before_tool_callback(self, *, tool, tool_args, tool_context):
        self.calls.append((tool_context.agent_name, tool.name))


def build(recorder: Recorder, max_calls: int = 50):
    researcher = LlmAgent(
        name="researcher",
        model=Researcher(),
        description="Looks up a company.",
        instruction="Research the company in the request.",
        tools=[lookup],
        mode="single_turn",
        include_contents="none",
    )
    applicant = LlmAgent(
        name="applicant",
        model=Applicant(),
        description="Sends the application.",
        instruction="Send the application.",
        tools=[FunctionTool(send_email, require_confirmation=True)],
        mode=APPLICANT_MODE,
        include_contents="none",
    )
    root = LlmAgent(
        name="orchestrator",
        model=Orchestrator(),
        instruction="Coordinate.",
        sub_agents=[researcher, applicant],
    )
    app = App(name="spike", root_agent=root, plugins=[recorder])
    sessions = InMemorySessionService()
    runner = Runner(app=app, session_service=sessions)
    return runner, sessions, RunConfig(max_llm_calls=max_calls)


async def run(runner, sessions, config, session_id, content):
    return [
        e
        async for e in runner.run_async(
            user_id="u", session_id=session_id, new_message=content, run_config=config
        )
    ]


def user_text(text):
    return types.Content(role="user", parts=[types.Part(text=text)])


def confirmation_id(events):
    for e in events:
        for p in (e.content.parts if e.content else []) or []:
            if p.function_call and p.function_call.name == CONFIRMATION:
                return p.function_call.id
    return None


def final_texts(events):
    return [
        (e.author, p.text)
        for e in events
        for p in ((e.content.parts if e.content else None) or [])
        if getattr(p, "text", None) and e.author != "user"
    ]


@pytest.fixture(autouse=True)
def clean():
    global APPLICANT_MODE
    APPLICANT_MODE = "single_turn"
    SENT.clear()
    for v in SEEN_BY_CHILD.values():
        v.clear()


async def drive(max_calls=50):
    recorder = Recorder()
    runner, sessions, config = build(recorder, max_calls)
    sid = uuid.uuid4().hex
    await sessions.create_session(app_name="spike", user_id="u", session_id=sid)
    first = await run(runner, sessions, config, sid, user_text(f"{SECRET} please go"))
    return recorder, runner, sessions, config, sid, first


@aio
async def test_a_plugin_sees_inner_calls_under_the_childs_name():
    recorder, *_ = await drive()
    assert ("researcher", "lookup") in recorder.calls
    assert ("orchestrator", "researcher") in recorder.calls  # the outer call, under the parent


@aio
async def test_b_child_never_sees_the_users_earlier_text():
    _recorder, runner, sessions, config, sid, first = await drive()
    cid = confirmation_id(first)
    assert cid, "the applicant should have paused for confirmation"
    answer = types.Content(
        role="user",
        parts=[
            types.Part(
                function_response=types.FunctionResponse(
                    id=cid, name=CONFIRMATION, response={"confirmed": True}
                )
            )
        ],
    )
    await run(runner, sessions, config, sid, answer)
    assert not any(SECRET in s for s in SEEN_BY_CHILD["researcher"])  # never resumed: clean
    # FINDING: after a confirmation resume the single_turn child is shown the root user message
    # (the user's own typed text; the parent's tool results and the research text stay out).
    assert any(SECRET in s for s in SEEN_BY_CHILD["applicant"])
    assert not any("Founded 2016" in s for s in SEEN_BY_CHILD["applicant"])


@aio
async def test_c_confirmation_pauses_then_resumes_in_the_same_session_and_d_parent_replies():
    _recorder, runner, sessions, config, sid, first = await drive()
    cid = confirmation_id(first)
    assert cid and SENT == [], "the email must not be sent before the yes"
    answer = types.Content(
        role="user",
        parts=[
            types.Part(
                function_response=types.FunctionResponse(
                    id=cid, name=CONFIRMATION, response={"confirmed": True}
                )
            )
        ],
    )
    second = await run(runner, sessions, config, sid, answer)
    assert SENT == ["d1"]
    assert ("orchestrator", "all done") in final_texts(second)  # (d) the parent speaks last


@aio
async def test_c_a_no_means_the_tool_does_not_run():
    _recorder, runner, sessions, config, sid, first = await drive()
    cid = confirmation_id(first)
    answer = types.Content(
        role="user",
        parts=[
            types.Part(
                function_response=types.FunctionResponse(
                    id=cid, name=CONFIRMATION, response={"confirmed": False}
                )
            )
        ],
    )
    await run(runner, sessions, config, sid, answer)
    assert SENT == []


@aio
async def test_e_call_cap_is_shared_between_parent_and_children():
    # parent plus children need five model calls before the pause; a cap of 3 must stop the run
    from google.adk.agents.invocation_context import LlmCallsLimitExceededError

    with pytest.raises(LlmCallsLimitExceededError):
        await drive(max_calls=3)
    assert SENT == []


@aio
async def test_task_mode_applicant_after_resume():
    """Same checks as b, c, d with the applicant in `mode="task"` (strict isolation scope)."""
    global APPLICANT_MODE
    APPLICANT_MODE = "task"
    _recorder, runner, sessions, config, sid, first = await drive()
    cid = confirmation_id(first)
    assert cid and SENT == []
    answer = types.Content(
        role="user",
        parts=[
            types.Part(
                function_response=types.FunctionResponse(
                    id=cid, name=CONFIRMATION, response={"confirmed": True}
                )
            )
        ],
    )
    second = await run(runner, sessions, config, sid, answer)
    assert SENT == ["d1"]  # the approved send ran
    assert not any(SECRET in s for s in SEEN_BY_CHILD["applicant"])  # strict isolation held
    # FINDING: after the resume the run ended on the tool response; the parent did not reply.
    assert ("orchestrator", "all done") not in final_texts(second)
