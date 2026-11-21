"""Failure injection (plan section 8): break a dependency on purpose and check the system fails safe.

1. The audit log goes down in the middle of a chat: no tool may run (an action nobody can see
   afterwards is not allowed to happen), and the chat gets a clear denial instead of a crash.
2. The Research agent's model is down: the chat agent gets a research_failed error and carries on;
   the failure is audited, nothing else runs because of it.
(The scoring pipeline's retry of a flaky model and a send that fails at the mail server are tested in
test_pipeline_e2e.py and test_application_e2e.py.)
"""
# ruff: noqa: F811  (the env fixture is imported from test_chat_e2e and used as an argument)

from google.adk.models.base_llm import BaseLlm

from src.backend.agents.researcher.builder import build_researcher
from src.backend.tools import research_tools
from src.backend.tools.research_company_tool import ResearchTool
from tests.test_chat_e2e import chat, env  # noqa: F401  (env is a fixture)


def test_fi1_when_the_audit_log_is_down_no_tool_runs_and_the_chat_survives(env, monkeypatch):
    store, harness = env

    def tool_ran(*a, **k):
        raise AssertionError("the tool ran although it could not be audited")

    monkeypatch.setattr(store, "list_uploads", tool_ran)
    harness.audit.close()  # the audit database is gone
    out = chat(harness, [("list_my_files", {})])
    assert out[0]["error"] == "denied_by_harness"
    assert (out[0]["step"], out[0]["code"]) == ("audit", "audit_unavailable")


class DownModel(BaseLlm):
    model: str = "down"

    async def generate_content_async(self, llm_request, stream=False):
        raise ConnectionError("model provider unreachable")
        yield  # pragma: no cover  (makes this an async generator)


def test_fi2_when_the_research_model_is_down_the_chat_gets_an_error_and_carries_on(
    env, monkeypatch
):
    _store, harness = env
    research_tools.register_research_tools(harness.registry)
    out = chat(
        harness,
        [("research_company", {"request": "Northwind Robotics"}), ("memory_read", {})],
        research=ResearchTool(build_researcher(DownModel(), "gemini-test")),
    )
    assert out[0]["error"] == "research_failed", out  # an error result, not an exception
    assert len(out) == 2 and "error" not in out[1], out  # the next tool still ran
    rows = {(r["agent_id"], r["tool"], r["decision"]) for r in harness.audit.rows()}
    assert ("advisor", "research_company", "allow") in rows
    assert ("advisor", "memory_read", "allow") in rows
