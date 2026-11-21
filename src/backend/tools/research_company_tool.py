"""The Research agent as a tool for the chat agent."""

import json

from google.adk.agents import LlmAgent
from google.adk.tools.agent_tool import AgentTool

from src.backend.agents.researcher.builder import build_researcher
from src.backend.security.sanitize import wrap_untrusted


class ResearchTool(AgentTool):
    """The Research agent as a tool for the chat agent (ADK's AgentTool). ADK runs it in its own
    nested run with the parent's plugins, so the harness checks every tool it calls. Its answer is
    validated against CompanySnapshot by ADK, then handed over as untrusted data: the facts come
    from web pages."""

    def __init__(self, agent: LlmAgent):
        super().__init__(agent)
        self.name = "research_company"  # the name the harness scopes, rate-limits and audits

    async def run_async(self, *, args, tool_context):
        try:
            result = await super().run_async(args=args, tool_context=tool_context)
        except Exception as e:  # noqa: BLE001  (a model or search outage must not end the chat)
            return {"error": "research_failed", "why": type(e).__name__}
        if not isinstance(result, dict):  # a failed run: ADK returns its error text
            return {"error": "research_failed", "why": str(result)[:150]}
        return {"snapshot": wrap_untrusted(json.dumps(result), "web")}


def research_tool(model, search_model) -> ResearchTool:
    return ResearchTool(build_researcher(model, search_model))
