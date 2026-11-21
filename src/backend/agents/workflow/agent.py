"""The job-fit app: the deterministic pipeline as root, with the harness plugin on the App.

The Analyst steps run inside the pipeline (see agents/workflow/pipeline.py); every tool call they make goes
through the one HarnessPlugin. The scripted harness demo is test code (tests/demo_agents/harness_demo).
"""

from google.adk.apps import App
from google.adk.plugins.reflect_retry_tool_plugin import ReflectAndRetryToolPlugin

from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.agents.workflow.pipeline import pipeline
from src.backend.harness.policy import build_harness
from src.backend.harness.registry import ToolRegistry
from src.backend.tools.fit_tools import register_fit_tools
from src.backend.tools.parse_tools import register_parse_tools
from src.config import settings

registry = ToolRegistry()
register_parse_tools(registry)
register_fit_tools(registry)
harness = build_harness(registry, settings)

root_agent = pipeline

app = App(
    name="workflow",
    root_agent=root_agent,
    plugins=[HarnessPlugin(harness), ReflectAndRetryToolPlugin(max_retries=1)],
)
