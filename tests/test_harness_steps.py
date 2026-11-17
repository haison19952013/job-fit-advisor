"""Harness steps 1-3 (validate, auth, scopes), tested without any LLM. Plan section 4.4."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import BaseModel, ConfigDict, Field

from src.backend.harness.audit import AuditLog
from src.backend.harness.auth import AgentCredential, AgentDirectory, hash_token
from src.backend.harness.core import Harness, ToolCall
from src.backend.harness.errors import Step
from src.backend.harness.registry import ToolRegistry
from src.backend.harness.spec import ToolSpec

# ---- tools and principals used by the tests --------------------------------------------------


class ParseCv(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: str = Field(min_length=1, max_length=64)
    pages: int = Field(ge=1, le=10)


class SendEmail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft_id: str


class FakeVerifier:
    def __init__(self, ok: bool):
        self.ok = ok

    def verify(self, token, tool, args, principal) -> bool:
        return self.ok and token == "good-approval"


EXPIRES = datetime(2030, 1, 1, tzinfo=UTC)


def make_harness(verifier=None) -> Harness:
    reg = ToolRegistry()
    reg.register(ToolSpec("parse_cv", ParseCv, frozenset({"cv:read"})))
    reg.register(ToolSpec("send_application_email", SendEmail, frozenset({"email:send"}), True))
    agents = {
        "analyst": AgentCredential(hash_token("analyst-secret"), frozenset({"cv:read"})),
        "researcher": AgentCredential(hash_token("researcher-secret"), frozenset({"web:read"})),
        "application": AgentCredential(
            hash_token("application-secret"), frozenset({"email:send"}), expires_at=EXPIRES
        ),
    }
    users = {hash_token("alice-key"): "alice", hash_token("bob-key"): "bob"}
    return Harness(reg, AgentDirectory(agents, users), AuditLog(":memory:"), verifier)


def call(tool="parse_cv", args=None, agent="analyst", token="analyst-secret", **kw) -> ToolCall:
    defaults = {"user_id": "alice", "user_key": "alice-key"}
    defaults.update(kw)
    return ToolCall(
        tool=tool,
        args={"file_id": "f1", "pages": 3} if args is None else args,
        agent_id=agent,
        agent_token=token,
        **defaults,
    )


def denied(decision, step: Step, code: str):
    assert not decision.allowed
    assert decision.denial.step == step and decision.denial.code == code, decision.denial


# ---- happy path -------------------------------------------------------------------------------


def test_allowed_call_returns_validated_args_and_principal():
    d = make_harness().check(call())
    assert d.allowed and d.denial is None
    assert d.args == ParseCv(file_id="f1", pages=3)
    assert d.principal.agent_id == "analyst" and d.principal.user_id == "alice"


# ---- step 1: schema ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        {"pages": 3},  # missing field
        {"file_id": "f1", "pages": "three"},  # wrong type
        {"file_id": "f1", "pages": 3, "recipient": "evil@x.test"},  # extra field
        {"file_id": "f1", "pages": 99},  # out of range
        {"file_id": "x" * 500, "pages": 3},  # oversized value
        {"file_id": "", "pages": 3},  # too short
    ],
)
def test_step1_rejects_bad_arguments(args):
    denied(make_harness().check(call(args=args)), Step.VALIDATE, "invalid_arguments")


def test_step1_unknown_tool_is_denied():
    denied(make_harness().check(call(tool="rm_rf")), Step.VALIDATE, "unknown_tool")


def test_step1_error_does_not_echo_submitted_values():
    d = make_harness().check(call(args={"file_id": "SECRET-VALUE", "pages": "x"}))
    assert "SECRET-VALUE" not in d.denial.message


def test_step1_runs_before_auth():
    # bad arguments AND no token: the first failing step is reported
    d = make_harness().check(call(args={}, token=None))
    denied(d, Step.VALIDATE, "invalid_arguments")


# ---- step 2: authentication -------------------------------------------------------------------


def test_step2_no_token():
    denied(make_harness().check(call(token=None)), Step.AUTH, "no_credentials")


def test_step2_wrong_token():
    denied(make_harness().check(call(token="guess")), Step.AUTH, "bad_token")


def test_step2_token_of_another_agent():
    # the researcher's valid token, presented as the analyst
    denied(make_harness().check(call(token="researcher-secret")), Step.AUTH, "bad_token")


def test_step2_unknown_agent():
    denied(make_harness().check(call(agent="ghost")), Step.AUTH, "no_credentials")


def test_step2_expired_token():
    h = make_harness()
    c = call("send_application_email", {"draft_id": "d1"}, "application", "application-secret")
    denied(h.check(c, now=EXPIRES + timedelta(seconds=1)), Step.AUTH, "expired_token")


def test_step2_user_key_used_with_another_users_id():
    # A13: alice's key, but the call names bob
    denied(make_harness().check(call(user_id="bob")), Step.AUTH, "user_mismatch")


def test_step2_missing_or_invalid_user_key():
    denied(make_harness().check(call(user_key=None)), Step.AUTH, "bad_user_key")
    denied(make_harness().check(call(user_key="nope")), Step.AUTH, "bad_user_key")


# ---- step 3: scopes and approval --------------------------------------------------------------


def test_step3_analyst_cannot_send_email():
    c = call("send_application_email", {"draft_id": "d1"}, "analyst", "analyst-secret")
    denied(make_harness().check(c), Step.SCOPES, "missing_scope")


def test_step3_researcher_cannot_read_cv():
    c = call(agent="researcher", token="researcher-secret")
    denied(make_harness().check(c), Step.SCOPES, "missing_scope")


def _send(**kw) -> ToolCall:
    return call(
        "send_application_email", {"draft_id": "d1"}, "application", "application-secret", **kw
    )


def test_step3_send_without_approval_token_is_denied():
    denied(make_harness().check(_send()), Step.SCOPES, "approval_required")


def test_step3_send_with_rejected_approval_token_is_denied():
    h = make_harness(FakeVerifier(ok=False))
    denied(h.check(_send(approval_token="good-approval")), Step.SCOPES, "approval_invalid")


def test_step3_default_verifier_denies_every_approval_token():
    # until the approval service exists, nothing can be approved
    denied(
        make_harness().check(_send(approval_token="good-approval")), Step.SCOPES, "approval_invalid"
    )


def test_step3_send_with_valid_approval_token_is_allowed():
    h = make_harness(FakeVerifier(ok=True))
    assert h.check(_send(approval_token="good-approval")).allowed


def test_step3_wrong_approval_token_is_denied():
    h = make_harness(FakeVerifier(ok=True))
    denied(h.check(_send(approval_token="other")), Step.SCOPES, "approval_invalid")


# ---- denial format and registry ---------------------------------------------------------------


def test_denial_dict_is_what_the_agent_sees():
    d = make_harness().check(call(token="guess")).denial.to_dict()
    assert d["error"] == "denied_by_harness" and d["step"] == "auth" and d["code"] == "bad_token"


def test_registry_rejects_unsafe_specs():
    class Loose(BaseModel):  # extra not forbidden
        x: int

    reg = ToolRegistry()
    with pytest.raises(ValueError, match="extra"):
        reg.register(ToolSpec("t", Loose, frozenset({"a"})))
    with pytest.raises(ValueError, match="scope"):
        reg.register(ToolSpec("t", ParseCv, frozenset()))
    reg.register(ToolSpec("t", ParseCv, frozenset({"a"})))
    with pytest.raises(ValueError, match="already"):
        reg.register(ToolSpec("t", ParseCv, frozenset({"a"})))
