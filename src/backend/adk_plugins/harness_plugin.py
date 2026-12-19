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
from opentelemetry import trace

from src.backend.harness.context import current_trace_id, current_user_key
from src.backend.harness.core import Decision, Harness, ToolCall
from src.backend.ops import metrics
from src.config import settings

log = logging.getLogger("harness")


def _session_id(tool_context) -> str | None:
    session = getattr(tool_context, "session", None)
    return getattr(session, "id", None)


def _squash(text: str) -> str:
    return " ".join(text.split()).casefold()


def _offered_queries(events) -> set[str]:
    """The messages the advisor itself offered as buttons (`suggest_next_steps`)."""
    return {
        _squash(str(step.get("query", "")))
        for event in events
        if event.author != "user"
        for part in (event.content.parts if event.content else None) or []
        if part.function_call and part.function_call.name == "suggest_next_steps"
        for step in (part.function_call.args or {}).get("steps") or []
        if isinstance(step, dict)
    }


def _user_text(tool_context) -> tuple[str, ...]:
    """What the user typed in this chat: the text of the session's user events. The model and the
    tools cannot add to it (their events have another author). A message that is exactly one the
    advisor offered as a button is left out: clicking it sends words the model wrote, so it is not
    proof of what the user said about themselves."""
    session = getattr(tool_context, "session", None)
    events = getattr(session, "events", None) or []
    offered = _offered_queries(events)
    return tuple(
        part.text
        for event in events
        if event.author == "user"
        for part in (event.content.parts if event.content else None) or []
        if part.text and _squash(part.text) not in offered
    )


class HarnessPlugin(BasePlugin):
    def __init__(self, harness: Harness):
        super().__init__(name="harness_plugin")
        self.harness = harness
        self._pending: dict[str, tuple[Decision, float, str, str]] = {}  # + agent, tool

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
            # the chat this run belongs to; outside a request (tests, evals) the ADK session
            trace_id=current_trace_id.get() or _session_id(tool_context),
            user_text=_user_text(tool_context),
        )
        decision = self.harness.check(call)
        denial = decision.denial
        span = trace.get_current_span()  # the tool's span, when tracing is on (else a no-op)
        span.set_attribute("harness.decision", "allow" if decision.allowed else "deny")
        if denial:
            span.set_attribute("harness.step", str(denial.step))
            span.set_attribute("harness.code", denial.code)
        metrics.record_decision(
            agent,
            tool.name,
            decision.allowed,
            "passed" if decision.allowed else str(denial.step),
            "" if decision.allowed else denial.code,
        )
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
        self._pending[tool_context.function_call_id] = (
            decision,
            time.perf_counter(),
            agent,
            tool.name,
        )
        return None

    async def after_tool_callback(self, *, tool, tool_args, tool_context, result) -> None:
        pending = self._pending.pop(tool_context.function_call_id, None)
        if pending is None:
            return  # a denied call: its audit row was written at decision time
        failed = isinstance(result, dict) and "error" in result
        self._finish(pending, "error" if failed else "ok")
        return

    async def after_model_callback(self, *, callback_context, llm_response):
        usage = llm_response.usage_metadata
        if usage is not None:  # streaming chunks and some errors carry none
            metrics.record_llm_call(
                callback_context.agent_name,
                settings.model_for_agent(callback_context.agent_name),
                usage.prompt_token_count or 0,
                usage.candidates_token_count or 0,
            )

    async def on_tool_error_callback(self, *, tool, tool_args, tool_context, error) -> dict | None:
        pending = self._pending.pop(tool_context.function_call_id, None)
        if pending is not None:
            self._finish(pending, f"exception:{type(error).__name__}")
        return None  # let ADK (or ReflectAndRetryToolPlugin) handle the error

    def _finish(self, pending: tuple[Decision, float, str, str], status: str) -> None:
        """Record the outcome. The tool has already run, so a logging failure must not turn its
        result into an exception; it is logged instead (the decision row already exists)."""
        decision, started, agent, tool = pending
        seconds = time.perf_counter() - started
        metrics.record_tool_finished(agent, tool, status, seconds)
        try:
            self.harness.finish(decision, status, seconds * 1000)
        except Exception:
            log.exception("could not record the result of an audited call")
