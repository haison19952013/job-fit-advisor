"""The job-fit app: the deterministic pipeline as root, with the harness plugin on the App.

The Analyst steps run inside the pipeline (see agents/pipeline.py); every tool call they make goes
through the one HarnessPlugin. The scripted harness demo lives in agents/harness_demo.
"""

from google.adk.apps import App

from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.agents.pipeline import JobFitPipeline
from src.backend.harness.policy import build_harness
from src.backend.harness.registry import ToolRegistry
from src.backend.tools.fit_tools import register_fit_tools
from src.backend.tools.parse_tools import register_parse_tools
from src.backend.tools.report_tools import register_report_tools
from src.config import settings

registry = ToolRegistry()
register_parse_tools(registry)
register_fit_tools(registry)
register_report_tools(registry)
harness = build_harness(registry, settings)

root_agent = JobFitPipeline(
    name="pipeline", description="Ranks job descriptions for one CV.", harness=harness
)

app = App(name="job_fit", root_agent=root_agent, plugins=[HarnessPlugin(harness)])
