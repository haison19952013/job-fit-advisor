"""The harness: run a tool call through steps 1-5; step 6 helpers live in execute.py.

    1 validate schema -> 2 authenticate -> 3 scopes/approval -> 4 rate limit -> 5 audit log

Every call produces exactly one audit row, allowed or denied. If the row cannot be written the
call is refused (fail closed): an action nobody can see afterwards is not allowed to happen.
"""

import logging
from dataclasses import dataclass, replace
from datetime import datetime

from pydantic import BaseModel

from .audit import AuditLog
from .auth import AgentDirectory, Principal
from .errors import Denial, Step
from .ratelimit import RateLimiter
from .registry import ToolRegistry
from .scopes import ApprovalVerifier, DenyAllVerifier, check_scopes
from .validate import validate

log = logging.getLogger("harness")


@dataclass(frozen=True)
class ToolCall:
    tool: str
    args: dict
    agent_id: str
    agent_token: str | None
    user_id: str
    user_key: str | None
    approval_token: str | None = None
    request_id: str | None = None  # groups the calls of one candidate request (per-request cap)
    trace_id: str | None = None  # ties the audit row to the OpenTelemetry trace


@dataclass(frozen=True)
class Decision:
    allowed: bool
    denial: Denial | None = None
    args: BaseModel | None = None  # the validated arguments, only when allowed
    principal: Principal | None = None
    audit_id: int | None = None


class Harness:
    def __init__(
        self,
        registry: ToolRegistry,
        directory: AgentDirectory,
        audit: AuditLog,
        verifier: ApprovalVerifier | None = None,
        limiter: RateLimiter | None = None,
    ):
        self.registry = registry
        self.directory = directory
        self.audit = audit
        self.verifier = verifier or DenyAllVerifier()
        self.limiter = limiter or RateLimiter()

    def check(self, call: ToolCall, now: datetime | None = None) -> Decision:
        return self._record(call, self._decide(call, now))

    def finish(
        self, decision: Decision, status: str, latency_ms: float, cost: float | None = None
    ) -> None:
        """Fill in the outcome (ok/error/timeout...) of an allowed call's audit row."""
        if decision.audit_id is not None:
            self.audit.record_result(decision.audit_id, status, latency_ms, cost)

    def _decide(self, call: ToolCall, now: datetime | None) -> Decision:
        spec = self.registry.get(call.tool)
        if spec is None:
            return Decision(
                False, Denial(Step.VALIDATE, "unknown_tool", f"unknown tool {call.tool!r}")
            )

        # 1. validate schema
        validated = validate(spec, call.args)
        if isinstance(validated, Denial):
            return Decision(False, validated)

        # 2. authenticate
        principal = self.directory.authenticate(
            call.agent_id, call.agent_token, call.user_id, call.user_key, now
        )
        if isinstance(principal, Denial):
            return Decision(False, principal)

        # 3. scopes (+ approval token for high-risk tools)
        denial = check_scopes(spec, principal, validated, call.approval_token, self.verifier)
        if denial is not None:
            return Decision(False, denial, principal=principal)

        # 4. rate limit (runs after the cheap checks, so rejected calls never use up the budget)
        denial = self.limiter.check(principal.agent_id, call.tool, spec.rate_limit, call.request_id)
        if denial is not None:
            return Decision(False, denial, principal=principal)

        return Decision(True, args=validated, principal=principal)

    def _record(self, call: ToolCall, decision: Decision) -> Decision:
        """5. audit log: one row per decision."""
        denial = decision.denial
        try:
            audit_id = self.audit.record_decision(
                trace_id=call.trace_id,
                user_id=call.user_id,
                agent_id=call.agent_id,
                tool=call.tool,
                args=call.args,
                decision="allow" if decision.allowed else "deny",
                step="passed" if decision.allowed else str(denial.step),
                code=None if decision.allowed else denial.code,
            )
        except Exception:
            log.exception("audit write failed")
            if decision.allowed:
                refused = Denial(
                    Step.AUDIT, "audit_unavailable", "refused: the call could not be recorded"
                )
                return Decision(False, refused, principal=decision.principal)
            return decision  # already denied; nothing more to refuse
        return replace(decision, audit_id=audit_id)
