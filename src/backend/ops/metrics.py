"""Prometheus metrics for the harness (AgentOps). Plain `prometheus_client` on its default registry,
served at GET /metrics.

Labels are agent, tool, decision and step only. Never a user id, argument or document text: metrics
are scraped without a key and must hold nothing personal.
"""

import logging

from prometheus_client import Counter, Histogram

from src.config import settings

log = logging.getLogger(__name__)

TOOL_CALLS = Counter(
    "harness_tool_calls_total",
    "Tool calls seen by the harness. step is the denying step, or 'passed' when allowed.",
    ["agent", "tool", "decision", "step", "code"],
)
TOOL_SECONDS = Histogram(
    "harness_tool_seconds",
    "Time a tool ran (allowed calls only). status is ok, error or exception:<Type>.",
    ["agent", "tool", "status"],
    buckets=(0.01, 0.05, 0.25, 1, 5, 15, 60, 180),
)
LLM_CALLS = Counter("llm_calls_total", "Model calls.", ["agent", "model"])
LLM_TOKENS = Counter("llm_tokens_total", "Model tokens.", ["agent", "model", "direction"])
LLM_COST = Counter("llm_cost_usd_total", "Estimated model cost in USD.", ["agent", "model"])

_warned: set[str] = set()


def record_decision(agent: str, tool: str, allowed: bool, step: str, code: str) -> None:
    decision = "allowed" if allowed else "denied"
    TOOL_CALLS.labels(agent, tool, decision, step, code or "").inc()


def record_tool_finished(agent: str, tool: str, status: str, seconds: float) -> None:
    TOOL_SECONDS.labels(agent, tool, status).observe(seconds)


def cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Cost of one call. LiteLLM's price table, unless prices are set in the settings (a model
    LiteLLM does not know, such as a new one, costs 0 there and would hide the spend)."""
    if settings.llm_price_in_per_mtok or settings.llm_price_out_per_mtok:
        return (
            prompt_tokens * settings.llm_price_in_per_mtok
            + completion_tokens * settings.llm_price_out_per_mtok
        ) / 1_000_000
    try:
        import litellm

        return sum(
            litellm.cost_per_token(
                model=model, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
            )
        )
    except Exception:  # noqa: BLE001 - an unknown model must not break the agent's call
        if model not in _warned:
            _warned.add(model)
            log.warning("no price for model %s: cost shown as 0 (set LLM_PRICE_* to fix)", model)
        return 0.0


def record_llm_call(agent: str, model: str, prompt_tokens: int, completion_tokens: int) -> None:
    LLM_CALLS.labels(agent, model).inc()
    LLM_TOKENS.labels(agent, model, "prompt").inc(prompt_tokens)
    LLM_TOKENS.labels(agent, model, "completion").inc(completion_tokens)
    LLM_COST.labels(agent, model).inc(cost_usd(model, prompt_tokens, completion_tokens))
