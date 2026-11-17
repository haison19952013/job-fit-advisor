"""The one enforcement point: every tool call of every agent goes through Harness.check().

Registered once on the `App`, so no agent or tool can bypass it. The harness logic itself is
plain Python (src/backend/harness) and is tested without ADK or an LLM; this file only adapts
ADK's callbacks to it.

Note: ADK also calls `after_tool_callback` for a call that `before_tool_callback` denied (with
the denial as the result), so denied calls are recognized by having no pending decision.
"""

import time

from google.adk.plugins.base_plugin import BasePlugin

from src.backend.harness.context import current_user_key
from src.backend.harness.core import Decision, Harness, ToolCall


class HarnessPlugin(BasePlugin):
    def __init__(self, harness: Harness, agent_tokens: dict[str, str]):
        super().__init__(name="harness_plugin")
        self.harness = harness
        self._tokens = agent_tokens
        self._pending: dict[str, tuple[Decision, float]] = {}

    async def before_tool_callback(self, *, tool, tool_args, tool_context) -> dict | None:
        agent = tool_context.agent_name
        call = ToolCall(
            tool=tool.name,
            args=dict(tool_args),
            agent_id=agent,
            agent_token=self._tokens.get(agent),
            user_id=tool_context.user_id,
            user_key=current_user_key.get(),
            approval_token=None,  # approval tokens arrive via the approval service (Sprint 4),
            # never from the model: the schemas forbid extra arguments
            request_id=tool_context.invocation_id,
        )
        decision = self.harness.check(call)
        if not decision.allowed:
            return decision.denial.to_dict()  # the tool never runs
        self._pending[tool_context.function_call_id] = (decision, time.perf_counter())
        return None

    async def after_tool_callback(self, *, tool, tool_args, tool_context, result) -> None:
        pending = self._pending.pop(tool_context.function_call_id, None)
        if pending is None:
            return  # a denied call: its audit row was written at decision time
        decision, started = pending
        failed = isinstance(result, dict) and "error" in result
        self.harness.finish(decision, "error" if failed else "ok", _ms(started))
        return

    async def on_tool_error_callback(self, *, tool, tool_args, tool_context, error) -> dict | None:
        pending = self._pending.pop(tool_context.function_call_id, None)
        if pending is not None:
            decision, started = pending
            self.harness.finish(decision, f"exception:{type(error).__name__}", _ms(started))
        return None  # let ADK (or ReflectAndRetryToolPlugin) handle the error


def _ms(started: float) -> float:
    return (time.perf_counter() - started) * 1000
