"""The harness: run a tool call through steps 1-5; step 6 (execute) is ADK running the tool, with
a node timeout and retry in the pipeline and ReflectAndRetryToolPlugin for tool errors.

    1 validate schema -> 2 authenticate -> 3 scopes/approval -> 4 rate limit -> 5 audit log

Every call produces exactly one audit row, allowed or denied. If the row cannot be written the
call is refused (fail closed): an action nobody can see afterwards is not allowed to happen.
"""

import logging
from dataclasses import dataclass, replace

from pydantic import BaseModel

from .audit import AuditLog
from .auth import Authenticator, Principal
from .errors import Denial, Step
from .ratelimit import RateLimiter
from .registry import ToolRegistry
from .scopes import ApprovalStore, check_approval, check_scopes
from .validate import validate

log = logging.getLogger("harness")


@dataclass(frozen=True)
class ToolCall:
    tool: str
    args: dict
    agent_id: str
    user_id: str
    user_key: str | None
    call_id: str | None = None  # ADK's function_call_id: the same on the call and its resume
    confirmed: bool | None = None  # the user's answer to an approval request; None = not asked
    trace_id: str | None = None  # ties the audit row to the OpenTelemetry trace
    # What the user themselves typed in this chat (from the session, never from the model or a
    # tool). Only a tool's `check` reads it, to prove a value came from the user.
    user_text: tuple[str, ...] = ()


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
        authenticator: Authenticator,
        audit: AuditLog,
        approvals: ApprovalStore | None = None,
        limiter: RateLimiter | None = None,
    ):
        self.registry = registry
        self.authenticator = authenticator
        self.audit = audit
        self.approvals = approvals
        self.limiter = limiter or RateLimiter()

    def check(self, call: ToolCall) -> Decision:
        return self._record(call, self._decide(call))

    def finish(
        self, decision: Decision, status: str, latency_ms: float, cost: float | None = None
    ) -> None:
        """Fill in the outcome (ok/error/timeout...) of an allowed call's audit row."""
        if decision.audit_id is not None:
            self.audit.record_result(decision.audit_id, status, latency_ms, cost)

    def _decide(self, call: ToolCall) -> Decision:
        spec = self.registry.get(call.tool)
        if spec is None:
            return Decision(
                False, Denial(Step.VALIDATE, "unknown_tool", f"unknown tool {call.tool!r}")
            )

        # 1. validate schema
        validated = validate(spec, call.args)
        if isinstance(validated, Denial):
            return Decision(False, validated)
        denial = spec.check(validated, call) if spec.check else None
        if denial is not None:
            return Decision(False, denial)

        # 2. authenticate
        principal = self.authenticator.authenticate(call.agent_id, call.user_id, call.user_key)
        if isinstance(principal, Denial):
            return Decision(False, principal)

        # 3. scopes, then the user's approval for high-risk tools
        denial = check_scopes(spec, principal)
        if denial is not None:
            return Decision(False, denial, principal=principal)
        digest = None
        if spec.requires_approval:
            denial, digest = check_approval(
                spec, principal, validated, call.call_id, call.confirmed, self.approvals
            )
            if denial is not None:
                return Decision(False, denial, principal=principal)

        # 4. rate limit (runs after the cheap checks, so rejected calls never use up the budget)
        denial = self.limiter.check(
            principal.user_id, principal.agent_id, call.tool, spec.rate_limit
        )
        if denial is not None:
            return Decision(False, denial, principal=principal)

        # An approval is used up here, after every other check passed, in one atomic step: a
        # replay or a second parallel call finds it already used. (If the audit write then fails
        # the call is refused and the user has to approve again: fail closed.)
        if digest is not None and not self.approvals.consume(call.call_id, call.user_id, digest):
            denial = Denial(Step.SCOPES, "approval_consumed", f"{call.tool}: approval already used")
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
