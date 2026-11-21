"""The apply app: the Application agent with the harness plugin on the App.

Started by the user for one scored job (session state `jd_file`). Every tool call goes through the
one HarnessPlugin; sending an email pauses for the user's approval (see harness/scopes.py).
"""

from google.adk.apps import App
from google.adk.plugins.reflect_retry_tool_plugin import ReflectAndRetryToolPlugin

from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.agents.job_application.builder import build_job_application
from src.backend.harness.policy import build_harness
from src.backend.harness.registry import ToolRegistry
from src.backend.tools.application_tools import register_application_tools
from src.config import settings

registry = ToolRegistry()
register_application_tools(registry)
harness = build_harness(registry, settings)

root_agent = build_job_application(settings.build_llm())

app = App(
    name="job_application",
    root_agent=root_agent,
    plugins=[HarnessPlugin(harness), ReflectAndRetryToolPlugin(max_retries=1)],
)
