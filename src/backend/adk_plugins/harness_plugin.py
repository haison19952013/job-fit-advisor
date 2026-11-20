"""The one enforcement point: every tool call of every agent goes through Harness.check().

Registered once on the `App`, so no agent or tool can bypass it. The harness logic itself is
plain Python (src/backend/harness) and is tested without ADK or an LLM; this file only adapts
ADK's callbacks to it.

Note: ADK also calls `after_tool_callback` for a call that `before_tool_callback` denied (with
the denial as the result), so denied calls are recognized by having no pending decision.
"""

import logging
import time

from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.set_model_response_tool import SetModelResponseTool

from src.backend.harness.context import current_user_key
from src.backend.harness.core import Decision, Harness, ToolCall

log = logging.getLogger("harness")


class HarnessPlugin(BasePlugin):
    def __init__(self, harness: Harness):
        super().__init__(name="harness_plugin")
        self.harness = harness
        self._pending: dict[str, tuple[Decision, float]] = {}

    async def before_tool_callback(self, *, tool, tool_args, tool_context) -> dict | None:
        # ADK adds this internal tool to an agent that has both tools and an output_schema. It
        # only hands the model's own final answer back to ADK (which validates it against the
        # schema); it has no side effect, so it is not a harness tool.
        if isinstance(tool, SetModelResponseTool):
            return None
        agent, confirmation = tool_context.agent_name, tool_context.tool_confirmation
        call = ToolCall(
            tool=tool.name,
            args=dict(tool_args),
            agent_id=agent,
            user_id=tool_context.user_id,
            user_key=current_user_key.get(),
            # The user's answer to an approval request, from ADK's confirmation flow: only a
            # response event sent by the user carries it, never the model or a tool argument.
            call_id=tool_context.function_call_id,
            confirmed=confirmation.confirmed if confirmation else None,
        )
        decision = self.harness.check(call)
        if not decision.allowed:
            if decision.denial.code == "approval_requested":
                # Pause here: ADK asks the user, and calls this tool again with their answer.
                tool_context.request_confirmation(
                    hint=decision.denial.message, payload={"approval_id": call.call_id}
                )
                tool_context.actions.skip_summarization = True
            return decision.denial.to_dict()  # the tool never runs
        # What was validated, scope-checked and audited must be what runs: ADK hands this same dict
        # to the tool, so replace its content with the validated arguments (defaults not added).
        tool_args.clear()
        tool_args.update(decision.args.model_dump(exclude_unset=True))
        self._pending[tool_context.function_call_id] = (decision, time.perf_counter())
        return None

    async def after_tool_callback(self, *, tool, tool_args, tool_context, result) -> None:
        pending = self._pending.pop(tool_context.function_call_id, None)
        if pending is None:
            return  # a denied call: its audit row was written at decision time
        decision, started = pending
        failed = isinstance(result, dict) and "error" in result
        self._finish(decision, "error" if failed else "ok", started)
        return

    async def on_tool_error_callback(self, *, tool, tool_args, tool_context, error) -> dict | None:
        pending = self._pending.pop(tool_context.function_call_id, None)
        if pending is not None:
            decision, started = pending
            self._finish(decision, f"exception:{type(error).__name__}", started)
        return None  # let ADK (or ReflectAndRetryToolPlugin) handle the error

    def _finish(self, decision: Decision, status: str, started: float) -> None:
        """Record the outcome. The tool has already run, so a logging failure must not turn its
        result into an exception; it is logged instead (the decision row already exists)."""
        try:
            self.harness.finish(decision, status, (time.perf_counter() - started) * 1000)
        except Exception:
            log.exception("could not record the result of an audited call")
