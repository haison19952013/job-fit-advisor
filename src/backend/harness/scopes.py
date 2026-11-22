"""Step 3: scopes (least privilege), plus the approval gate for high-risk tools.

Approval is enforced here, in code, never in a prompt. ADK supplies the pause and resume (the
user answers with a function response the model cannot author) and the single use of that answer.
What ADK does not give is added here: the approval is bound to the exact content (a hash of the
payload the server resolves), it expires, it belongs to one user, and every step is audited.
"""

import hashlib
import json
from typing import Protocol

from pydantic import BaseModel

from src.config import settings

from .auth import Principal
from .context import current_trace_id
from .errors import Denial, Step
from .spec import ToolSpec


class ApprovalStore(Protocol):
    """Where approval rows live (services/approvals.py). One row per tool call, keyed by the ADK
    function_call_id and the user."""

    def create(
        self,
        call_id: str,
        user_id: str,
        tool: str,
        payload_hash: str,
        payload: dict,
        ttl_s: int,
        trace_id: str | None = None,
    ) -> None: ...

    def get(self, call_id: str, user_id: str) -> dict | None: ...

    def reject(self, call_id: str, user_id: str) -> None: ...

    def consume(self, call_id: str, user_id: str, payload_hash: str) -> bool:
        """Atomically mark a pending, unexpired row with this hash as used. True only once."""
        ...


def payload_hash(tool: str, user_id: str, payload: dict) -> str:
    canonical = json.dumps(
        {"tool": tool, "user": user_id, "payload": payload}, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def check_scopes(spec: ToolSpec, principal: Principal) -> Denial | None:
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
    return None


def check_approval(
    spec: ToolSpec,
    principal: Principal,
    args: BaseModel,
    call_id: str | None,
    confirmed: bool | None,
    store: ApprovalStore | None,
) -> tuple[Denial | None, str | None]:
    """Return (denial, payload_hash). `confirmed` is the user's answer from ADK's confirmation:
    None until the user has answered. No denial means the call may go on (the row is consumed
    after the rate limit, see Harness._decide)."""

    def deny(code: str, message: str) -> tuple[Denial, None]:
        return Denial(Step.SCOPES, code, message), None

    if store is None or spec.payload is None or not call_id:
        return deny("approval_unavailable", f"{spec.name} needs approval, which is not set up")
    payload = spec.payload(principal.user_id, args)
    if payload is None:
        return deny("approval_payload_unresolved", f"{spec.name}: nothing to approve was found")
    digest = payload_hash(spec.name, principal.user_id, payload)
    if confirmed is None:  # first call: record what the user is asked to approve, then pause
        store.create(
            call_id,
            principal.user_id,
            spec.name,
            digest,
            payload,
            settings.limits.approval_ttl_s,
            trace_id=current_trace_id.get(),  # the chat that asked, so the Logs can place it
        )
        return deny("approval_requested", f"{spec.name} is waiting for the user's approval")
    if not confirmed:
        store.reject(call_id, principal.user_id)
        return deny("approval_rejected", f"the user rejected {spec.name}")
    row = store.get(call_id, principal.user_id)
    if row is not None and row["status"] == "expired":
        return deny("approval_expired", f"the approval for {spec.name} has expired")
    if row is None or row["status"] != "pending" or row["payload_hash"] != digest:
        # not asked for, already used, or the content changed after the user saw it
        return deny("approval_invalid", f"the approval does not cover this {spec.name} call")
    return None, digest
