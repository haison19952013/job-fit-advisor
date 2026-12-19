"""The chat app: the advisor agent with the harness plugin on the App.

Every tool call, including the parse and score steps of the pipeline that `score_jobs` runs inside
its own run, is checked by the one harness (each step under its own identity).
"""

from google.adk.apps import App
from google.adk.plugins.reflect_retry_tool_plugin import ReflectAndRetryToolPlugin

from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.agents.advisor.builder import build_chat_agent
from src.backend.agents.job_application.builder import build_job_application
from src.backend.agents.researcher.builder import build_researcher
from src.backend.harness.policy import build_harness
from src.backend.harness.registry import ToolRegistry
from src.backend.services.vector_memory import notes
from src.backend.tools.application_tools import register_application_tools
from src.backend.tools.chat_tools import make_score_jobs, register_chat_tools
from src.backend.tools.fit_tools import register_fit_tools
from src.backend.tools.memory_tools import register_memory_tools
from src.backend.tools.parse_tools import register_parse_tools
from src.backend.tools.research_tools import register_research_tools
from src.config import settings

registry = ToolRegistry()
register_chat_tools(registry)
register_research_tools(registry)  # the Research agent's tools
register_application_tools(registry)  # the Application agent's tools
register_parse_tools(registry)  # the pipeline steps that score_jobs starts use these
register_fit_tools(registry)
register_memory_tools(registry)  # remember / recall (used only when QDRANT_URL is set)
harness = build_harness(registry, settings)


def search_model() -> str:
    """Google search needs a Gemini model; only the search sub-agent uses it."""
    settings.export_provider_env()
    return settings.model_name("search")


root_agent = build_chat_agent(
    settings.build_llm("advisor"),
    make_score_jobs(harness),
    sub_agents=[
        build_researcher(
            settings.build_llm("research"),
            search_model() if settings.google_search_enabled else None,
            google=settings.google_search_enabled,
        ),
        build_job_application(settings.build_llm("apply")),
    ],
    memory=notes.enabled,
)

app = App(
    name="advisor",
    root_agent=root_agent,
    plugins=[HarnessPlugin(harness), ReflectAndRetryToolPlugin(max_retries=1)],
)
