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
  - **one trace per chat**: `turn_span` roots each turn in a span "chat turn" whose trace id IS the
    chat's session id (the 32 hex characters; `SessionTraceIds`), so every turn of a chat, and
    everything under it
    (agent runs, model calls, tool calls with the harness decision), is one trace. Paste the
    session id into Grafana > Explore > Tempo > TraceID to open the whole chat. The root span says
    how the turn ended (`chat.turn.outcome`), not just that a request came in.
No user id and no document text goes into a span.
"""

import logging
import os
import re
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.sdk.trace.sampling import (
    Decision,
    ParentBased,
    Sampler,
    SamplingResult,
)
from opentelemetry.trace import SpanKind, Status, StatusCode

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


API_SPAN_PREFIX = "fastapi."  # FastAPI's own spans (argument parsing, serialization)


def is_api_span(span) -> bool:
    """A web request span (GET /logs/chats, POST /files ...) or one of FastAPI's own."""
    return span.kind == SpanKind.SERVER or span.name.startswith(API_SPAN_PREFIX)


class AgentSpansOnly(SpanExporter):
    """Passes on every span except the API's: the trace is about the agents (turn, agent runs,
    model calls, tool calls), and one trace per web request would bury the chats."""

    def __init__(self, inner: SpanExporter):
        self.inner = inner

    def export(self, spans):
        return self.inner.export([s for s in spans if not is_api_span(s)])

    def shutdown(self) -> None:
        self.inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self.inner.force_flush(timeout_millis)


def make_provider(exporter: SpanExporter) -> TracerProvider:
    """A tracer provider that sends to `exporter` (agent spans only), skips monitoring paths and
    stamps the chat id."""
    provider = TracerProvider(
        resource=Resource.create(
            {"service.name": os.environ.get("OTEL_SERVICE_NAME", SERVICE_NAME)}
        ),
        sampler=ParentBased(root=QuietPaths()),
        id_generator=SessionTraceIds(),
    )
    provider.add_span_processor(ChatSessionProcessor())
    provider.add_span_processor(BatchSpanProcessor(AgentSpansOnly(exporter)))
    return provider


def session_trace_id(session_id: str | None) -> int | None:
    """The chat's session id as a trace id; None when it is not 32 hex characters (or all zeros)."""
    if not session_id or not re.fullmatch(r"[0-9a-f]{32}", session_id):
        return None
    return int(session_id, 16) or None


class SessionTraceIds(RandomIdGenerator):
    """A new root span made while a chat is current gets the chat's session id as its trace id, so
    every turn of one chat is one trace. Everything else keeps a random id."""

    def generate_trace_id(self) -> int:
        return session_trace_id(current_trace_id.get()) or super().generate_trace_id()


@contextmanager
def turn_span(session_id: str, agent: str, kind: str):
    """The root span of one chat turn (`kind`: "message" or "approval_answer"). It starts a trace
    of its own (an empty parent context, not the HTTP request that started the turn). A no-op when
    tracing is off. The caller sets `chat.turn.outcome` and may record an exception."""
    tracer = trace.get_tracer(SERVICE_NAME)
    with tracer.start_as_current_span(
        "chat turn",
        context=Context(),
        attributes={SESSION_ATTRIBUTE: session_id, "chat.agent": agent, "chat.turn.kind": kind},
    ) as span:
        yield span


def end_turn(span, outcome: str, error: BaseException | None = None, **attributes) -> None:
    """Say how the turn ended: ok, empty_retry_gave_up, timeout or error (red in Tempo)."""
    span.set_attribute("chat.turn.outcome", outcome)
    for key, value in attributes.items():
        span.set_attribute(f"chat.turn.{key}", value)
    if outcome != "ok":
        span.set_status(Status(StatusCode.ERROR, outcome))
    if error is not None:
        span.record_exception(error)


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
