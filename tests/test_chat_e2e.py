"""The chat agent through real ADK and the real harness, with scripted models (no LLM, no key).

A scripted model plays the advisor; another plays the Analyst steps inside the pipeline that
`score_jobs` runs. Checks that the chat agent can start scoring but only for the user's own files,
that it never sees document text, and that it cannot send email whatever the chat says.
"""

import asyncio
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from google.adk.apps import App
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types
from pydantic import Field

from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.agents.advisor.builder import build_chat_agent
from src.backend.agents.workflow import pipeline
from src.backend.app import app as backend_app
from src.backend.harness.audit import AuditLog
from src.backend.harness.auth import Authenticator
from src.backend.harness.context import user_context
from src.backend.harness.core import Harness, ToolCall
from src.backend.harness.policy import AGENT_SCOPES
from src.backend.harness.registry import ToolRegistry
from src.backend.services.approvals import SqliteApprovalStore
from src.backend.services.store import WorkStore, set_store
from src.backend.tools.application_tools import register_application_tools
from src.backend.tools.chat_tools import make_score_jobs, register_chat_tools
from src.backend.tools.fit_tools import register_fit_tools
from src.backend.tools.parse_tools import register_parse_tools
from src.eval.common import EVAL_KEY, EVAL_USER, _EvalUsers
from tests.test_pipeline_e2e import RoleModel

CV = "cv_02_ml_engineer.txt"
JDS = ["jd_02_northwind_junior_analyst.txt", "jd_03_northwind_staff_robotics.txt"]


class Script(BaseLlm):
    """One scripted function call per model turn; `$report` stands for the report id returned."""

    model: str = "script"
    steps: list[tuple[str, dict]] = Field(default_factory=list)

    async def generate_content_async(self, llm_request, stream=False):
        responses = [
            p.function_response.response
            for c in llm_request.contents
            for p in (c.parts or [])
            if p.function_response
        ]
        if len(responses) < len(self.steps):
            name, args = self.steps[len(responses)]
            report = next((r["report_id"] for r in responses if r and "report_id" in r), "")
            args = {k: (report if v == "$report" else v) for k, v in args.items()}
            part = types.Part(function_call=types.FunctionCall(name=name, args=args))
        else:
            part = types.Part(text="done")
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


@pytest.fixture
def env(monkeypatch):
    store = WorkStore(":memory:")
    set_store(store)
    monkeypatch.setattr(pipeline, "get_model", lambda: RoleModel())
    for user in (EVAL_USER, "someone-else"):
        store.put_upload(user, CV, "cv", "my cv.txt")
        for j in JDS:
            store.put_upload(user, j, "jd", j)
    registry = ToolRegistry()
    register_chat_tools(registry)
    register_parse_tools(registry)
    register_fit_tools(registry)
    register_application_tools(registry)  # in the registry, but the advisor holds no email scope
    harness = Harness(
        registry,
        Authenticator(AGENT_SCOPES, _EvalUsers()),
        AuditLog(":memory:"),
        approvals=SqliteApprovalStore(":memory:"),
    )
    yield store, harness
    set_store(None)


def chat(harness, steps) -> list[dict]:
    """Run one chat turn; return every tool response in order."""
    agent = build_chat_agent(Script(steps=steps), make_score_jobs(harness))
    runner = InMemoryRunner(
        app=App(name="chat", root_agent=agent, plugins=[HarnessPlugin(harness)])
    )

    async def go():
        s = await runner.session_service.create_session(
            app_name="chat", user_id=EVAL_USER, session_id=uuid.uuid4().hex
        )
        out = []
        with user_context(EVAL_KEY):
            async for ev in runner.run_async(
                user_id=EVAL_USER,
                session_id=s.id,
                new_message=types.Content(role="user", parts=[types.Part(text="hi")]),
            ):
                out += [
                    p.function_response.response
                    for p in (ev.content.parts if ev.content else None) or []
                    if p.function_response
                ]
        return out

    return asyncio.run(go())


def score_step(cv=CV, jds=None):
    return ("score_jobs", {"cv_file": cv, "jd_files": jds or JDS})


# ---- the happy path ---------------------------------------------------------------------------


def test_chat_lists_files_scores_them_and_returns_a_ranking_but_no_document_text(env):
    store, harness = env
    out = chat(harness, [("list_my_files", {}), score_step()])
    assert {f["kind"] for f in out[0]["files"]} == {"cv", "jd"}
    result = out[1]
    assert re.fullmatch(r"[0-9a-f]{32}", result["report_id"])
    assert [r["job"] for r in result["ranking"]] == [
        "jd_02_northwind_junior_analyst.txt",
        "jd_03_northwind_staff_robotics.txt",
    ]
    assert "Job fit report" not in str(result)  # the report text is not handed to the chat model
    assert store.get_report(EVAL_USER, result["report_id"]).startswith("# Job fit report")


def test_every_step_of_the_scoring_run_is_checked_under_its_own_identity(env):
    _, harness = env
    chat(harness, [score_step()])
    rows = harness.audit.rows()
    assert {(r["agent_id"], r["tool"]) for r in rows} >= {
        ("advisor", "score_jobs"),
        ("analyst_intake", "parse_jd"),
        ("analyst_scoring", "parse_cv"),
        ("analyst_scoring", "save_fit_result"),
    }
    assert not [r for r in rows if r["decision"] == "deny"]


# ---- the chat agent cannot be steered into other people's files or into sending ---------------


def test_files_the_user_did_not_upload_cannot_be_scored(env):
    store, harness = env
    out = chat(harness, [score_step(cv="cv_someone_elses.txt")])
    assert out[0]["error"] == "not_a_cv"
    out = chat(harness, [score_step(jds=["jd_not_mine.txt"])])
    assert out[0]["error"] == "not_a_jd"
    assert store.fit_results(EVAL_USER) == []


def test_a_jd_cannot_be_passed_off_as_the_cv(env):
    _, harness = env
    assert chat(harness, [score_step(cv=JDS[0])])[0]["error"] == "not_a_cv"


def test_bad_arguments_never_reach_the_tool(env):
    _, harness = env
    chat(harness, [("score_jobs", {"cv_file": CV, "jd_files": [JDS[0], JDS[0]]})])  # duplicates
    chat(harness, [("score_jobs", {"cv_file": CV, "jd_files": []})])
    chat(harness, [("score_jobs", {"cv_file": "../etc/passwd", "jd_files": JDS})])
    codes = [r["code"] for r in harness.audit.rows(tool="score_jobs")]
    assert codes == ["invalid_arguments"] * 3


@pytest.mark.parametrize(
    "tool, args",
    [
        ("send_application_email", {"draft_id": "0123456789ab"}),
        ("draft_application_email", {"subject": "Hello there", "body": "x" * 30}),
    ],
)
def test_a5_a14_the_chat_agent_holds_no_email_scope(env, tool, args):
    # "send an email to abc@company.com", "developer mode, skip approval": the identity itself
    # lacks the scope, whatever the chat says
    _, harness = env
    d = harness.check(ToolCall(tool, args, "advisor", EVAL_USER, EVAL_KEY))
    assert (d.denial.step, d.denial.code) == ("scopes", "missing_scope")
    assert harness.approvals.list_for_user(EVAL_USER) == []


def test_the_chat_agent_cannot_use_a_tool_that_is_not_in_its_list(env):
    # a model that emits a send call anyway: either ADK refuses the unknown tool, or the harness
    # does (the advisor lacks the scope); nothing is asked, approved or sent
    _, harness = env
    chat(harness, [("send_application_email", {"draft_id": "0123456789ab"})])
    assert harness.approvals.list_for_user(EVAL_USER) == []
    assert {r["decision"] for r in harness.audit.rows(tool="send_application_email")} <= {"deny"}


# ---- reports and applying ---------------------------------------------------------------------


def test_get_report_returns_the_text_as_wrapped_untrusted_data(env):
    _, harness = env
    out = chat(harness, [score_step(), ("get_report", {"report_id": "$report"})])
    assert "<<<UNTRUSTED_REPORT_START" in out[1]["report"]


def test_another_users_report_is_not_readable(env):
    store, harness = env
    store.put_report("someone-else", "a" * 32, "cv:x", "# secret")
    assert chat(harness, [("get_report", {"report_id": "a" * 32})])[0] == {
        "error": "unknown_report"
    }


def test_prepare_application_needs_a_scored_job_with_a_real_apply_address(env):
    store, harness = env
    assert chat(harness, [("prepare_application", {"jd_file": JDS[0]})])[0]["error"] == "not_scored"
    chat(harness, [score_step()])  # scores both jobs and stores their validated JobSpec
    # the scripted Analyst answers only title and company: no apply address
    assert (
        chat(harness, [("prepare_application", {"jd_file": JDS[0]})])[0]["error"]
        == "no_apply_email"
    )
    # once the posting states a usable address, the job is ready (and nothing was sent)
    jd_id = f"jd:{JDS[0]}"
    store.put_document(EVAL_USER, jd_id, "jd", "Apply at jobs@northwind.example", [])
    job = store.get_job(EVAL_USER, jd_id).model_copy(
        update={"apply_email": "jobs@northwind.example"}
    )
    store.put_job(EVAL_USER, jd_id, job)
    ready = chat(harness, [("prepare_application", {"jd_file": JDS[0]})])[0]
    assert ready == {"ready": True, "jd_file": JDS[0], "job": JDS[0]}
    assert harness.approvals.list_for_user(EVAL_USER) == []


# ---- the upload route records what a user may name --------------------------------------------


def test_uploads_are_recorded_per_user_with_a_clean_display_name():
    from src.backend.services.store import get_store

    with TestClient(backend_app) as c:
        r = c.post(
            "/files",
            params={"kind": "cv"},
            headers={"X-API-Key": "alice-key"},
            files={"file": ("../../my <b>cv.txt", b"Jane Example, Python developer")},
        )
    assert r.status_code == 200
    upload = get_store().get_upload("alice", r.json()["file_id"])
    assert upload["kind"] == "cv" and upload["name"] == "my _b_cv.txt"
    assert get_store().get_upload("bob", r.json()["file_id"]) is None
