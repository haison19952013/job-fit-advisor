"""The chat agent's tools. It talks to the user and starts work; it never reads a document and
never sends anything.

- `list_my_files`: the files attached in this chat (id, kind, display name). A new chat starts empty.
- `score_jobs`: run the scoring pipeline (the ADK Workflow) on one CV and 1-10 JDs. Only files
  attached in this chat, of the right kind, are accepted. Returns the report id and the ranking
  (names and numbers), never document text: the chat page fetches the report itself.
- `research_company`: run the Research agent on one company name (it never sees the CV). The
  snapshot comes back wrapped as untrusted data, since it quotes web pages.
- `memory_read`: what the user scored before (names, scores and counts; no document text).
- `get_report`: the report text for follow-up questions, wrapped as untrusted data (it quotes
  the candidate's CV and the postings).
- `prepare_application`: confirm a scored job can be applied to. It sends nothing: the page then
  starts the Application agent, whose send is held for the user's approval.
"""

import re
import uuid

from google.adk.apps import App
from google.adk.plugins.reflect_retry_tool_plugin import ReflectAndRetryToolPlugin
from google.adk.runners import InMemoryRunner
from google.adk.tools import ToolContext
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.agents.intake.output import IntakeError, parse_model_output
from src.backend.agents.researcher.agent import build_researcher
from src.backend.agents.workflow import pipeline as pipeline_module
from src.backend.harness.core import Harness
from src.backend.harness.registry import ToolRegistry
from src.backend.harness.spec import RateLimit, ToolSpec
from src.backend.models.contracts import CompanySnapshot
from src.backend.security.sanitize import wrap_untrusted
from src.backend.services import memory
from src.backend.services.report import rank
from src.backend.services.store import get_store
from src.backend.tools.application_tools import _verified_recipient
from src.config import settings

_FILE_ID = r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}$"
_REPORT_ID = r"^[0-9a-f]{32}$"
_REPORT_ANSWER = re.compile(r"report_id: ([0-9a-f]{32})")


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScoreArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cv_file: str = Field(pattern=_FILE_ID)
    jd_files: list[str] = Field(min_length=1, max_length=pipeline_module.MAX_JDS)

    @field_validator("jd_files")
    @classmethod
    def _unique_file_ids(cls, files: list[str]) -> list[str]:
        if len(set(files)) != len(files) or not all(re.fullmatch(_FILE_ID, j) for j in files):
            raise ValueError("jd_files must be unique file ids")
        return files


class ReportArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report_id: str = Field(pattern=_REPORT_ID)


class ResearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9 .&'-]{1,79}$")


class PrepareArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    jd_file: str = Field(pattern=_FILE_ID)


def _user(tool_context: ToolContext | None) -> str:
    return tool_context.user_id if tool_context else "local"


def _chat(tool_context: ToolContext | None) -> str | None:
    """The chat these tools run in: the advisor can only name files attached in this chat."""
    return tool_context.session.id if tool_context else None


def list_my_files(tool_context: ToolContext | None = None) -> dict:
    """List the files attached in this chat: file_id, kind ("cv" or "jd") and name."""
    return {"files": get_store().list_uploads(_user(tool_context), _chat(tool_context))}


def memory_read(tool_context: ToolContext | None = None) -> dict:
    """What the user scored before: job name, overall score, fit, and how many times it was scored."""
    return {"history": memory.history(_user(tool_context))}


def get_report(report_id: str, tool_context: ToolContext | None = None) -> dict:
    """Return the text of a finished report, to answer the user's questions about it."""
    markdown = get_store().get_report(_user(tool_context), report_id)
    if markdown is None:
        return {"error": "unknown_report"}
    return {"report": wrap_untrusted(markdown, "report")}


def prepare_application(jd_file: str, tool_context: ToolContext | None = None) -> dict:
    """Check that the user can apply to a scored job. It sends nothing; the user is shown a draft
    and must approve it before anything is sent."""
    user_id, store = _user(tool_context), get_store()
    upload = store.get_upload(user_id, jd_file, _chat(tool_context))
    if upload is None or upload["kind"] != "jd" or store.get_job(user_id, f"jd:{jd_file}") is None:
        return {"error": "not_scored", "why": "score this job first"}
    if _verified_recipient(user_id, f"jd:{jd_file}") is None:
        return {"error": "no_apply_email", "why": "the posting has no usable apply email"}
    return {"ready": True, "jd_file": jd_file, "job": upload["name"]}


def make_score_jobs(harness: Harness):
    """`score_jobs` bound to the harness that checks the pipeline steps it starts."""

    async def score_jobs(
        cv_file: str, jd_files: list[str], tool_context: ToolContext | None = None
    ) -> dict:
        """Score the user's CV against 1 to 10 job descriptions and build the report. Use the
        file_id values from list_my_files. Takes about 15 seconds per job."""
        user_id, store = _user(tool_context), get_store()
        chat_id = _chat(tool_context)
        cv = store.get_upload(user_id, cv_file, chat_id)
        jds = [store.get_upload(user_id, j, chat_id) for j in jd_files]
        if cv is None or cv["kind"] != "cv":
            return {"error": "not_a_cv", "why": "cv_file must be a CV the user uploaded"}
        if any(j is None or j["kind"] != "jd" for j in jds):
            return {"error": "not_a_jd", "why": "every jd_files entry must be an uploaded job"}

        app = App(
            name="scoring_run",
            root_agent=pipeline_module.pipeline,
            plugins=[HarnessPlugin(harness), ReflectAndRetryToolPlugin(max_retries=1)],
        )
        runner = InMemoryRunner(app=app)
        session = await runner.session_service.create_session(
            app_name="scoring_run",
            user_id=user_id,
            session_id=uuid.uuid4().hex,
            state={"cv_file": cv_file, "jd_files": jd_files},
        )
        answer = ""
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text="score these jobs")]),
        ):
            for part in (event.content.parts if event.content else None) or []:
                answer = part.text or answer
        found = _REPORT_ANSWER.search(answer)
        if not found:
            return {"error": "scoring_failed", "why": answer[:200]}

        names = {f"jd:{j['file_id']}": j["name"] for j in jds}
        results = [r for r in store.fit_results(user_id, f"cv:{cv_file}") if r.jd_id in names]
        return {
            "report_id": found.group(1),
            "ranking": [
                {
                    "job": names[r.jd_id],
                    "jd_file": r.jd_id[3:],
                    "overall": r.overall,
                    "bucket": r.bucket,
                }
                for r in rank(results)
            ],
            "not_scored": [n for j, n in names.items() if j not in {r.jd_id for r in results}],
        }

    return score_jobs


def get_research_model():
    """The model the Research agent runs on (a function so tests can replace it)."""
    return settings.build_llm()


def get_search_model() -> str:
    """Google search needs a Gemini model; only the search sub-agent uses it."""
    settings.export_provider_env()
    return settings.gemini_model


def make_research_company(harness: Harness):
    """`research_company` bound to the harness that checks every tool the Research agent calls."""

    async def research_company(company: str, tool_context: ToolContext | None = None) -> dict:
        """Research one company on the web and in the company database: a short snapshot with
        sources and dates, and what is unknown. Takes about 20 seconds."""
        user_id = _user(tool_context)
        app = App(
            name="research_run",
            root_agent=build_researcher(get_research_model(), get_search_model()),
            plugins=[HarnessPlugin(harness), ReflectAndRetryToolPlugin(max_retries=1)],
        )
        runner = InMemoryRunner(app=app)
        session = await runner.session_service.create_session(
            app_name="research_run", user_id=user_id, session_id=uuid.uuid4().hex
        )
        answer = ""
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session.id,
            new_message=types.Content(
                role="user", parts=[types.Part(text=f"Research this company: {company}")]
            ),
        ):
            for part in (event.content.parts if event.content else None) or []:
                answer = part.text or answer
        try:
            snapshot = parse_model_output(CompanySnapshot, answer)
        except IntakeError as e:
            return {"error": "research_failed", "why": str(e)[:150]}
        # the facts come from web pages: hand them to the chat agent as untrusted data
        return {"snapshot": wrap_untrusted(snapshot.model_dump_json(), "web")}

    return research_company


def register_chat_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec("list_my_files", NoArgs, frozenset({"db:read"}), rate_limit=RateLimit(60, 3600))
    )
    registry.register(
        ToolSpec("memory_read", NoArgs, frozenset({"memory:read"}), rate_limit=RateLimit(60, 3600))
    )
    registry.register(
        ToolSpec(
            "research_company",
            ResearchArgs,
            frozenset({"web:search"}),
            rate_limit=RateLimit(6, 3600),
        )
    )
    registry.register(
        ToolSpec("get_report", ReportArgs, frozenset({"db:read"}), rate_limit=RateLimit(60, 3600))
    )
    registry.register(
        ToolSpec("score_jobs", ScoreArgs, frozenset({"fit:write"}), rate_limit=RateLimit(6, 3600))
    )
    registry.register(
        ToolSpec(
            "prepare_application",
            PrepareArgs,
            frozenset({"approval:request"}),
            rate_limit=RateLimit(30, 3600),
        )
    )
