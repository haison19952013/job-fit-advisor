"""Prometheus metrics: every harness decision is counted by agent, tool, decision and step; model
tokens and cost are counted; /metrics serves them without a key and carries no user data."""

import asyncio
from types import SimpleNamespace

from fastapi.testclient import TestClient
from google.genai import types as genai_types
from prometheus_client import REGISTRY

from src.backend.adk_plugins.harness_plugin import HarnessPlugin
from src.backend.app import app
from src.backend.ops import metrics
from src.config import settings
from tests.test_e2e_harness import client, run_turn  # noqa: F401  (client is a fixture)


def sample(name: str, **labels) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_a_run_counts_allowed_and_denied_calls_by_step(client):  # noqa: F811
    calls = "harness_tool_calls_total"
    allowed = {
        "agent": "analyst",
        "tool": "echo",
        "decision": "allowed",
        "step": "passed",
        "code": "",
    }
    invalid = {
        "agent": "analyst",
        "tool": "echo",
        "decision": "denied",
        "step": "validate",
        "code": "invalid_arguments",
    }
    scopes = {
        "agent": "analyst",
        "tool": "send_application_email",
        "decision": "denied",
        "step": "scopes",
        "code": "missing_scope",
    }
    before = [sample(calls, **x) for x in (allowed, invalid, scopes)]
    runs_before = sample("harness_tool_seconds_count", agent="analyst", tool="echo", status="ok")
    assert run_turn(client, session="metrics-1").status_code == 200
    after = [sample(calls, **x) for x in (allowed, invalid, scopes)]
    assert [b - a for a, b in zip(before, after, strict=True)] == [1, 1, 1]
    # only the allowed call ran, so only it has a latency
    assert sample("harness_tool_seconds_count", agent="analyst", tool="echo", status="ok") == (
        runs_before + 1
    )


def test_model_calls_count_tokens_and_cost(monkeypatch):
    monkeypatch.setattr(settings, "llm_price_in_per_mtok", 2.0)
    monkeypatch.setattr(settings, "llm_price_out_per_mtok", 10.0)
    labels = {"agent": "advisor", "model": settings.active_model}
    before = (
        sample("llm_calls_total", **labels),
        sample("llm_tokens_total", direction="prompt", **labels),
        sample("llm_cost_usd_total", **labels),
    )
    plugin = HarnessPlugin(SimpleNamespace())
    response = SimpleNamespace(
        usage_metadata=genai_types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1000, candidates_token_count=100
        )
    )
    asyncio.run(
        plugin.after_model_callback(
            callback_context=SimpleNamespace(agent_name="advisor"), llm_response=response
        )
    )
    # a chunk without usage is not a model call
    asyncio.run(
        plugin.after_model_callback(
            callback_context=SimpleNamespace(agent_name="advisor"),
            llm_response=SimpleNamespace(usage_metadata=None),
        )
    )
    assert sample("llm_calls_total", **labels) == before[0] + 1
    assert sample("llm_tokens_total", direction="prompt", **labels) == before[1] + 1000
    assert abs(sample("llm_cost_usd_total", **labels) - before[2] - 0.003) < 1e-9


def test_an_unknown_model_costs_zero_instead_of_failing(monkeypatch):
    monkeypatch.setattr(settings, "llm_price_in_per_mtok", 0.0)
    monkeypatch.setattr(settings, "llm_price_out_per_mtok", 0.0)
    assert metrics.cost_usd("no-such-provider/no-such-model", 1000, 100) == 0.0


def test_metrics_endpoint_needs_no_key_and_holds_no_user_data(client):  # noqa: F811
    run_turn(client, session="metrics-2")  # the demo app fills the shared registry
    with TestClient(app) as backend:
        body = backend.get("/metrics")  # the real backend, no X-API-Key
    assert body.status_code == 200 and "harness_tool_calls_total" in body.text
    assert "alice" not in body.text  # labels are agent, tool and step, never the user
