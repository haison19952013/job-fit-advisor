from google.adk.agents import LlmAgent
from google.adk.apps import App

from src.backend.adk_plugins.logging_plugin import ToolLogPlugin

from .fake_llm import FakeLlm


def echo(text: str) -> dict:
    """Echo text back."""
    return {"echoed": text}


def blocked() -> dict:
    """A tool the plugin should deny."""
    return {"ran": True}


root_agent = LlmAgent(name="hello", model=FakeLlm(), instruction="test", tools=[echo, blocked])

app = App(name="job_fit", root_agent=root_agent, plugins=[ToolLogPlugin(deny={"blocked"})])
