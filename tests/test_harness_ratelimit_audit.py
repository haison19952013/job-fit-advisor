"""Harness steps 4 (rate limit) and 5 (audit log), without any LLM."""

import sqlite3

import pytest
import sqlalchemy.exc
from pydantic import BaseModel, ConfigDict

from src.backend.harness.audit import AuditLog, redact
from src.backend.harness.auth import Authenticator
from src.backend.harness.core import Harness, ToolCall
from src.backend.harness.errors import Step
from src.backend.harness.ratelimit import RateLimiter
from src.backend.harness.registry import ToolRegistry
from src.backend.harness.spec import RateLimit, ToolSpec


class Echo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


class FakeUsers:
    def __init__(self, keys):
        self.keys = keys

    def lookup(self, api_key):
        return self.keys.get(api_key) if api_key else None

    def scopes_of(self, user_id):
        return frozenset({"cv:read"})


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def make(limit=None, clock=None, audit=None):
    reg = ToolRegistry()
    reg.register(ToolSpec("echo", Echo, frozenset({"cv:read"}), rate_limit=limit))
    scopes = {"analyst": frozenset({"cv:read"}), "other": frozenset({"cv:read"})}
    users = FakeUsers({"alice-key": "alice", "bob-key": "bob"})
    limiter = RateLimiter(clock or Clock())
    audit = audit or AuditLog(":memory:")
    return Harness(reg, Authenticator(scopes, users), audit, limiter=limiter), audit


def call(**kw) -> ToolCall:
    base = {
        "tool": "echo",
        "args": {"text": "hi"},
        "agent_id": "analyst",
        "user_id": "alice",
        "user_key": "alice-key",
    }
    return ToolCall(**{**base, **kw})


# ---- step 4: rate limit -----------------------------------------------------------------------


def test_burst_is_throttled_then_refills():
    clock = Clock()
    h, _ = make(RateLimit(calls=3, per_seconds=60), clock=clock)
    results = [h.check(call()).allowed for _ in range(100)]
    assert results == [True] * 3 + [False] * 97  # burst of 100: only the bucket size gets through

    denial = h.check(call()).denial
    assert (denial.step, denial.code) == (Step.RATE_LIMIT, "rate_limited")
    assert "retry in" in denial.message

    clock.t += 20  # 3 calls / 60 s = one token per 20 s
    assert h.check(call()).allowed
    assert not h.check(call()).allowed


def test_buckets_are_separate_per_agent_and_tool():
    h, _ = make(RateLimit(calls=1, per_seconds=60))
    assert h.check(call()).allowed
    assert not h.check(call()).allowed
    assert h.check(call(agent_id="other")).allowed  # different agent, own bucket


def test_one_users_burst_does_not_use_up_another_users_budget():
    h, _ = make(RateLimit(calls=2, per_seconds=60))
    assert [h.check(call()).allowed for _ in range(5)] == [True, True, False, False, False]
    bob = {"user_id": "bob", "user_key": "bob-key"}
    assert h.check(call(**bob)).allowed and h.check(call(**bob)).allowed  # bob's own bucket


def test_denied_calls_do_not_use_up_the_budget():
    h, _ = make(RateLimit(calls=1, per_seconds=60))
    for _ in range(20):
        assert not h.check(call(user_key="wrong")).allowed  # fails at auth, before step 4
    assert h.check(call()).allowed  # the single real token is still there


# ---- step 5: audit log ------------------------------------------------------------------------


def test_every_decision_writes_exactly_one_row_with_the_right_step():
    h, audit = make(RateLimit(calls=1, per_seconds=60))
    h.check(call())  # allow
    h.check(call(args={}))  # deny: validate
    h.check(call(user_key="x"))  # deny: auth
    h.registry._tools["echo"] = ToolSpec("echo", Echo, frozenset({"web:read"}))
    h.check(call())  # deny: scopes
    rows = audit.rows()
    assert [(r["decision"], r["step"]) for r in rows] == [
        ("allow", "passed"),
        ("deny", "validate"),
        ("deny", "auth"),
        ("deny", "scopes"),
    ]
    assert len({r["id"] for r in rows}) == 4


def test_rate_limit_denial_is_logged_with_its_step():
    h, audit = make(RateLimit(calls=1, per_seconds=60))
    h.check(call())
    h.check(call())
    row = audit.rows(decision="deny")[0]
    assert (row["step"], row["code"]) == ("rate_limit", "rate_limited")


def test_row_carries_identity_trace_and_redacted_args():
    h, audit = make()
    h.check(
        call(
            args={"text": "mail me at jane.doe@example.com or +84 912 345 678"},
            trace_id="trace-1",
        )
    )
    row = audit.rows()[0]
    assert (row["user_id"], row["agent_id"], row["tool"]) == ("alice", "analyst", "echo")
    assert row["trace_id"] == "trace-1" and len(row["args_hash"]) == 64
    assert "jane.doe@example.com" not in row["args"] and "[EMAIL]" in row["args"]
    assert "912 345 678" not in row["args"] and "[PHONE]" in row["args"]


def test_redact_masks_secrets_by_key_and_keeps_only_length_and_hash_of_long_text():
    secret_cv = "Jane Doe, 12 Example Street. " + "x" * 500
    out = redact({"api_key": "sk-123", "nested": {"password": "pw", "ok": 1}, "cv": secret_cv})
    assert out["api_key"] == "[REDACTED]" and out["nested"]["password"] == "[REDACTED]"
    assert out["nested"]["ok"] == 1
    assert out["cv"].startswith("[529 chars, sha256:") and "Jane" not in out["cv"]


def test_denial_of_unauthenticated_call_is_logged_too():
    h, audit = make()
    h.check(call(agent_id="ghost"))
    assert audit.rows()[0]["step"] == "auth"


def test_result_is_filled_in_once_after_execution():
    h, audit = make()
    d = h.check(call())
    h.finish(d, "ok", 12.5, cost=0.001)
    row = audit.rows()[0]
    assert (row["result_status"], row["latency_ms"], row["cost"]) == ("ok", 12.5, 0.001)
    with pytest.raises(sqlalchemy.exc.DBAPIError, match="immutable"):
        h.finish(d, "error", 1.0)  # a second write is refused by the database


def test_log_is_append_only_at_the_database_level():
    h, audit = make()
    h.check(call())
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        audit._db.raw("DELETE FROM audit")
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        audit._db.raw("UPDATE audit SET decision = 'deny'")
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        audit._db.raw("UPDATE audit SET agent_id = 'someone_else'")


def test_fails_closed_when_the_audit_log_cannot_be_written():
    h, audit = make()
    audit.close()  # simulate a broken database
    d = h.check(call())
    assert not d.allowed
    assert (d.denial.step, d.denial.code) == (Step.AUDIT, "audit_unavailable")


def test_audit_file_persists_between_instances(tmp_path):
    path = str(tmp_path / "audit.db")
    h, audit = make(audit=AuditLog(path))
    h.check(call())
    audit.close()
    assert len(AuditLog(path).rows()) == 1


def test_rows_rejects_unknown_filter_columns():
    _, audit = make()
    with pytest.raises(ValueError):
        audit.rows(**{"1=1; DROP TABLE audit; --": "x"})


# ---- the plugin ------------------------------------------------------------------------------


def test_the_tool_runs_on_the_arguments_the_harness_validated():
    import asyncio
    from types import SimpleNamespace

    from src.backend.adk_plugins.harness_plugin import HarnessPlugin
    from src.backend.harness.context import user_context

    class Num(BaseModel):
        model_config = ConfigDict(extra="forbid")
        n: int

    h, _ = make()
    h.registry.register(ToolSpec("num", Num, frozenset({"cv:read"})))
    plugin = HarnessPlugin(h)
    ctx = SimpleNamespace(
        agent_name="analyst", user_id="alice", function_call_id="f1", tool_confirmation=None
    )
    tool_args = {"n": "5"}  # a string the schema coerces; ADK would re-validate it differently
    with user_context("alice-key"):
        denied = asyncio.run(
            plugin.before_tool_callback(
                tool=SimpleNamespace(name="num"), tool_args=tool_args, tool_context=ctx
            )
        )
    assert denied is None and tool_args == {"n": 5}  # replaced in place with the validated value
