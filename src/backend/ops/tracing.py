"""Traces (AgentOps): ADK already records OpenTelemetry spans for every agent run, model call and
tool call, with start time and duration. This turns the export on and keeps it safe and readable.

Off unless `OTLP_ENDPOINT` is set (for example http://localhost:4318: Tempo in src/deployment/compose.yaml,
read in Grafana). Then:
  - spans are sent to that endpoint over OTLP/HTTP (the provider is built here, in `make_provider`);
  - message content is switched OFF in the spans. ADK puts prompts, replies and tool arguments in
    them by default, and a CV is personal data; the Logs page and the audit log are where
    arguments are shown, redacted;
  - every span gets `chat.session_id`: the chat's session id, the same id the Logs page and the
    audit rows use, so one chat can be followed from the Logs page into its trace;
  - requests to /metrics and /healthz are not traced: Prometheus asks every few seconds, and those
    traces would bury the real ones.
No user id and no document text goes into a span.
"""

import logging
import os

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import (
    Decision,
    ParentBased,
    Sampler,
    SamplingResult,
)

from src.backend.harness.context import current_trace_id
from src.config import settings

log = logging.getLogger(__name__)
SESSION_ATTRIBUTE = "chat.session_id"
SERVICE_NAME = "job-fit-advisor"
UNTRACED_PATHS = ("/metrics", "/healthz", "/readyz")


class ChatSessionProcessor(SpanProcessor):
    """Stamps each new span with the chat it belongs to (set per request by api/ai.py)."""

    def on_start(self, span, parent_context=None) -> None:
        chat = current_trace_id.get()
        if chat:
            span.set_attribute(SESSION_ATTRIBUTE, chat)


class QuietPaths(Sampler):
    """Drops the trace of a request to a monitoring path (its child spans follow: see ParentBased)."""

    def should_sample(self, parent_context, trace_id, name, kind=None, attributes=None, *a, **k):
        seen = " ".join([name or "", *(str(v) for v in (attributes or {}).values())])
        if any(path in seen for path in UNTRACED_PATHS):
            return SamplingResult(Decision.DROP)
        return SamplingResult(Decision.RECORD_AND_SAMPLE, attributes)

    def get_description(self) -> str:
        return "QuietPaths"


def make_provider(exporter: SpanExporter) -> TracerProvider:
    """A tracer provider that sends to `exporter`, skips monitoring paths and stamps the chat id."""
    provider = TracerProvider(
        resource=Resource.create(
            {"service.name": os.environ.get("OTEL_SERVICE_NAME", SERVICE_NAME)}
        ),
        sampler=ParentBased(root=QuietPaths()),
    )
    provider.add_span_processor(ChatSessionProcessor())
    provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider


_started = False


def setup_tracing() -> bool:
    """Turn the export on if an endpoint is set. Returns whether it is on (once per process: the
    provider can only be set once, and every create_app() calls this)."""
    global _started
    if not settings.otlp_endpoint:
        return False
    if _started:
        return True
    _started = True
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    os.environ["ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"] = "false"  # prompts and replies stay out
    endpoint = settings.otlp_endpoint.rstrip("/") + "/v1/traces"
    trace.set_tracer_provider(make_provider(OTLPSpanExporter(endpoint=endpoint)))
    log.info("traces go to %s", endpoint)
    return True
