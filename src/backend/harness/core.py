"""The harness: run a tool call through steps 1-3 (steps 4-6 are added in later sprint days)."""

from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel

from .auth import AgentDirectory, Principal
from .errors import Denial, Step
from .registry import ToolRegistry
from .scopes import ApprovalVerifier, DenyAllVerifier, check_scopes
from .validate import validate


@dataclass(frozen=True)
class ToolCall:
    tool: str
    args: dict
    agent_id: str
    agent_token: str | None
    user_id: str
    user_key: str | None
    approval_token: str | None = None


@dataclass(frozen=True)
class Decision:
    allowed: bool
    denial: Denial | None = None
    args: BaseModel | None = None  # the validated arguments, only when allowed
    principal: Principal | None = None


class Harness:
    def __init__(
        self,
        registry: ToolRegistry,
        directory: AgentDirectory,
        verifier: ApprovalVerifier | None = None,
    ):
        self.registry = registry
        self.directory = directory
        self.verifier = verifier or DenyAllVerifier()

    def check(self, call: ToolCall, now: datetime | None = None) -> Decision:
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

        # 4. rate limit, 5. audit log, 6. execute: added on Sprint 1 days 2 and 3
        return Decision(True, args=validated, principal=principal)
