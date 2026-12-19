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
    provider.id_generator = tracing.SessionTraceIds()  # as make_provider sets it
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


def test_every_turn_of_a_chat_is_one_trace_whose_id_is_the_session_id(client, spans):
    sid = new_session(client)
    assert run_turn(client, session_id=sid).status_code == 200
    assert run_turn(client, session_id=sid).status_code == 200
    same_chat = [
        s
        for s in spans.get_finished_spans()
        if s.attributes.get(tracing.SESSION_ATTRIBUTE) == sid
        and not tracing.is_api_span(s)  # dropped by the exporter in production
    ]
    assert {s.context.trace_id for s in same_chat} == {int(sid, 16)}  # both turns, all spans
    roots = [s for s in same_chat if s.name == "chat turn"]
    assert len(roots) == 2
    assert {r.attributes["chat.turn.kind"] for r in roots} == {"message"}
    assert {r.attributes["chat.turn.outcome"] for r in roots} == {"ok"}
    assert all(r.attributes["chat.turn.events"] > 0 for r in roots)
    assert all(r.parent is None for r in roots)  # real roots: Tempo can name the trace
    tool_spans = [s for s in same_chat if s.name.startswith("execute_tool")]
    assert tool_spans  # the agent's work hangs under the turn, not beside it
    assert all(s.parent is not None for s in tool_spans)


def test_a_session_id_that_is_not_hex_gets_a_trace_of_its_own():
    assert tracing.session_trace_id("not-a-session") is None
    assert tracing.session_trace_id("0" * 32) is None
    assert tracing.session_trace_id(None) is None
    assert tracing.session_trace_id("a" * 32) == int("a" * 32, 16)


def test_a_failed_turn_is_marked_in_red_with_its_outcome():
    from opentelemetry.trace import StatusCode

    exporter = InMemorySpanExporter()
    provider = tracing.make_provider(exporter)
    tracer = provider.get_tracer("t")
    with tracer.start_as_current_span("chat turn") as span:
        tracing.end_turn(span, "timeout", TimeoutError("slow"), events=3)
    (done,) = (
        exporter.get_finished_spans() or provider.force_flush() and exporter.get_finished_spans()
    )
    assert (
        done.attributes["chat.turn.outcome"] == "timeout"
        and done.attributes["chat.turn.events"] == 3
    )
    assert done.status.status_code == StatusCode.ERROR
    assert any(e.name == "exception" for e in done.events)


def test_web_request_spans_are_not_exported():
    from opentelemetry.trace import SpanKind

    exporter = InMemorySpanExporter()
    provider = tracing.make_provider(exporter)
    tracer = provider.get_tracer("t")
    with tracer.start_as_current_span("GET /logs/chats", kind=SpanKind.SERVER):
        pass
    with (
        tracer.start_as_current_span("chat turn"),
        tracer.start_as_current_span("execute_tool echo"),
    ):
        pass
    with tracer.start_as_current_span("fastapi.serialization"):
        pass
    provider.force_flush()
    assert sorted(s.name for s in exporter.get_finished_spans()) == [
        "chat turn",
        "execute_tool echo",
    ]


def test_the_chats_dashboard_is_valid_and_reads_the_fields_the_backend_sets():
    import json

    from src.paths import ROOT

    path = ROOT / "src" / "deployment" / "grafana" / "dashboards" / "chats.json"
    board = json.loads(path.read_text(encoding="utf-8"))
    assert board["uid"] == "chats"
    queries = [
        t["query"] for p in board["panels"] for t in p.get("targets", []) if t.get("queryType")
    ]
    assert queries and all(
        p["datasource"]["uid"] == "tempo" for p in board["panels"] if p.get("targets")
    )
    joined = " ".join(queries)
    # attribute names the dashboard asks for are the ones the code writes
    for name in (
        "chat turn",
        "chat.session_id",
        "chat.turn.outcome",
        "chat.turn.kind",
        "chat.turn.events",
    ):
        assert name in joined
    assert "harness.decision" in joined and "harness.step" in joined and "harness.code" in joined
