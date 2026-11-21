"""Tracing: off unless an endpoint is set, no prompts or replies in spans, and every span of a chat
carries the chat's session id (the id the Logs page uses), with the harness's decision on the tool.
"""
# ruff: noqa: F811  (the client fixture is imported and used as an argument)

import os

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from src.backend.ops import tracing
from src.config import settings
from tests.test_e2e_harness import client, new_session, run_turn  # noqa: F401


@pytest.fixture(scope="module")
def spans():
    """An in-memory exporter on the process's tracer provider, with our chat-id stamp."""
    exporter = InMemorySpanExporter()
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    provider.add_span_processor(tracing.ChatSessionProcessor())
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return exporter


def test_tracing_is_off_without_an_endpoint(monkeypatch):
    monkeypatch.setattr(settings, "otlp_endpoint", "")
    assert tracing.setup_tracing() is False


def test_turning_tracing_on_keeps_prompts_and_replies_out_of_spans(monkeypatch):
    made = []
    monkeypatch.setattr(settings, "otlp_endpoint", "http://localhost:4318")
    monkeypatch.setattr(tracing, "_started", False)
    monkeypatch.setattr(tracing.trace, "set_tracer_provider", made.append)
    monkeypatch.delenv("ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS", raising=False)
    assert tracing.setup_tracing() is True
    assert os.environ.pop("ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS") == "false"
    assert len(made) == 1 and isinstance(made[0], TracerProvider)
    assert tracing.setup_tracing() is True and len(made) == 1  # a second app does not redo it


def test_monitoring_requests_are_not_traced_but_chat_requests_are():
    from opentelemetry.sdk.trace.sampling import Decision

    sampler = tracing.QuietPaths()

    def decision(name, **attrs):
        return sampler.should_sample(None, 1, name, None, attrs).decision

    assert decision("GET /metrics") == Decision.DROP
    assert decision("GET", **{"url.path": "/healthz"}) == Decision.DROP
    assert decision("POST /ai/run", **{"url.path": "/ai/run"}) == Decision.RECORD_AND_SAMPLE
    assert decision("execute_tool echo") == Decision.RECORD_AND_SAMPLE


def test_the_spans_of_a_chat_carry_its_session_id_and_the_harness_decision(client, spans):
    sid = new_session(client)
    assert run_turn(client, session_id=sid).status_code == 200
    mine = [
        s for s in spans.get_finished_spans() if s.attributes.get(tracing.SESSION_ATTRIBUTE) == sid
    ]
    names = {s.name for s in mine}
    assert any(n.startswith("execute_tool") for n in names), names
    decisions = {
        (s.attributes.get("gen_ai.tool.name"), s.attributes.get("harness.decision"))
        for s in mine
        if s.attributes.get("harness.decision")
    }
    assert ("echo", "allow") in decisions and ("send_application_email", "deny") in decisions
    assert all(s.end_time >= s.start_time for s in mine)  # every span has a start and an end
