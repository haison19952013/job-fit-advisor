"""Step 3: scopes (least privilege), plus the approval-token gate for high-risk tools."""

from typing import Protocol

from pydantic import BaseModel

from .auth import Principal
from .errors import Denial, Step
from .spec import ToolSpec


class ApprovalVerifier(Protocol):
    def verify(self, token: str, tool: str, args: BaseModel, principal: Principal) -> bool: ...


class DenyAllVerifier:
    """Stub until the approval service exists (Sprint 4): no approval token is ever valid."""

    def verify(self, token: str, tool: str, args: BaseModel, principal: Principal) -> bool:
        return False


def check_scopes(
    spec: ToolSpec,
    principal: Principal,
    args: BaseModel,
    approval_token: str | None,
    verifier: ApprovalVerifier,
) -> Denial | None:
    missing = spec.scopes - principal.agent_scopes
    if missing:
        return Denial(
            Step.SCOPES,
            "missing_scope",
            f"agent {principal.agent_id!r} lacks scope(s) {sorted(missing)} for {spec.name}",
        )
    missing = spec.scopes - principal.user_scopes
    if missing:
        return Denial(
            Step.SCOPES,
            "user_missing_scope",
            f"user {principal.user_id!r} lacks scope(s) {sorted(missing)} for {spec.name}",
        )
    if spec.requires_approval:
        if not approval_token:
            return Denial(Step.SCOPES, "approval_required", f"{spec.name} needs an approval token")
        if not verifier.verify(approval_token, spec.name, args, principal):
            return Denial(
                Step.SCOPES, "approval_invalid", f"approval token rejected for {spec.name}"
            )
    return None
