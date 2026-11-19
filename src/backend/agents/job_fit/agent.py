from google.adk.agents import LlmAgent
from google.adk.apps import App

from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.harness.policy import build_harness
from src.backend.harness.registry import ToolRegistry
from src.backend.tools.demo_tools import echo, register_demo_tools, send_application_email
from src.backend.tools.parse_tools import register_parse_tools
from src.config import settings

from .fake_llm import FakeLlm

registry = ToolRegistry()
register_demo_tools(registry)
register_parse_tools(registry)  # wired to the Analyst in day 3
harness = build_harness(registry, settings)

# The agent's name is its identity for the harness: it selects the scope set in harness/policy.py.
root_agent = LlmAgent(
    name="analyst",
    model=FakeLlm(),
    instruction="test",
    tools=[echo, send_application_email],
)

app = App(name="job_fit", root_agent=root_agent, plugins=[HarnessPlugin(harness)])
