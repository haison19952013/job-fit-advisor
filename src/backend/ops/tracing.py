"""Traces (AgentOps): ADK already records OpenTelemetry spans for every agent run, model call and
tool call, with start time and duration. This only turns the export on and keeps it safe.

Off unless `OTLP_ENDPOINT` is set (for example http://localhost:4318: Tempo in src/ops/compose.yaml,
read in Grafana). Then:
  - ADK's own setup (`maybe_set_otel_providers`) creates the exporter from the standard OTEL_*
    variables, so there is no tracing code of ours between the span and Tempo;
  - message content is switched OFF in the spans. ADK puts prompts, replies and tool arguments in
    them by default, and a CV is personal data; the Logs page and the audit log are where
    arguments are shown, redacted;
  - every span gets `chat.session_id`: the chat's session id, the same id the Logs page and the
    audit rows use, so one chat can be followed from the Logs page into its trace.
No user id and no document text goes into a span.
"""

import logging
import os

from google.adk.telemetry.setup import maybe_set_otel_providers
from opentelemetry import trace
from opentelemetry.sdk.trace import SpanProcessor

from src.backend.harness.context import current_trace_id
from src.config import settings

log = logging.getLogger(__name__)
SESSION_ATTRIBUTE = "chat.session_id"
SERVICE_NAME = "job-fit-advisor"


class ChatSessionProcessor(SpanProcessor):
    """Stamps each new span with the chat it belongs to (set per request by api/ai.py)."""

    def on_start(self, span, parent_context=None) -> None:
        chat = current_trace_id.get()
        if chat:
            span.set_attribute(SESSION_ATTRIBUTE, chat)


def setup_tracing() -> bool:
    """Turn the export on if an endpoint is set. Returns whether it did."""
    if not settings.otlp_endpoint:
        return False
    os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = settings.otlp_endpoint
    os.environ.setdefault("OTEL_SERVICE_NAME", SERVICE_NAME)
    os.environ["ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"] = "false"  # prompts and replies stay out
    maybe_set_otel_providers()
    provider = trace.get_tracer_provider()
    if not hasattr(provider, "add_span_processor"):
        log.warning("tracing is configured, but no OpenTelemetry provider is active")
        return False
    provider.add_span_processor(ChatSessionProcessor())
    log.info("traces go to %s", settings.otlp_endpoint)
    return True
