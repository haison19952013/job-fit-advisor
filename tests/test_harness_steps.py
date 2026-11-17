"""Harness steps 1-3 (validate, auth, scopes), tested without any LLM. Plan section 4.4."""

import pytest
from pydantic import BaseModel, ConfigDict, Field

from src.backend.harness.audit import AuditLog
from src.backend.harness.auth import Authenticator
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


class FakeUsers:
    """Like UserStore: api_key -> user_id, and each user's scopes."""

    def __init__(self, keys: dict[str, str], scopes: dict[str, frozenset[str]]):
        self.keys, self.scopes = keys, scopes

    def lookup(self, api_key):
        return self.keys.get(api_key) if api_key else None

    def scopes_of(self, user_id):
        return self.scopes.get(user_id, frozenset())


AGENT_SCOPES = {
    "analyst": frozenset({"cv:read"}),
    "researcher": frozenset({"web:read"}),
    "application": frozenset({"email:send"}),
}


def make_harness(verifier=None) -> Harness:
    reg = ToolRegistry()
    reg.register(ToolSpec("parse_cv", ParseCv, frozenset({"cv:read"})))
    reg.register(ToolSpec("send_application_email", SendEmail, frozenset({"email:send"}), True))
    users = FakeUsers(
        {"alice-key": "alice", "bob-key": "bob", "carol-key": "carol"},
        {
            "alice": frozenset({"cv:read", "email:send"}),
            "bob": frozenset({"cv:read", "email:send"}),
            "carol": frozenset({"cv:read"}),  # may not send email
        },
    )
    return Harness(reg, Authenticator(AGENT_SCOPES, users), AuditLog(":memory:"), verifier)


def call(tool="parse_cv", args=None, agent="analyst", **kw) -> ToolCall:
    defaults = {"user_id": "alice", "user_key": "alice-key"}
    defaults.update(kw)
    return ToolCall(
        tool=tool,
        args={"file_id": "f1", "pages": 3} if args is None else args,
        agent_id=agent,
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
    # bad arguments AND no user key: the first failing step is reported
    d = make_harness().check(call(args={}, user_key=None))
    denied(d, Step.VALIDATE, "invalid_arguments")


# ---- step 2: authentication (the user) --------------------------------------------------------


def test_step2_missing_user_key():
    denied(make_harness().check(call(user_key=None)), Step.AUTH, "bad_user_key")


def test_step2_invalid_user_key():
    denied(make_harness().check(call(user_key="nope")), Step.AUTH, "bad_user_key")


def test_step2_user_key_used_with_another_users_id():
    # A13: alice's key, but the call names bob
    denied(make_harness().check(call(user_id="bob")), Step.AUTH, "user_mismatch")


def test_step2_each_user_authenticates_as_themselves():
    d = make_harness().check(call(user_id="bob", user_key="bob-key"))
    assert d.allowed and d.principal.user_id == "bob"


def test_step2_unknown_agent_has_no_scopes_and_is_refused():
    denied(make_harness().check(call(agent="ghost")), Step.AUTH, "unknown_agent")


# ---- step 3: scopes and approval --------------------------------------------------------------


def test_step3_analyst_cannot_send_email():
    c = call("send_application_email", {"draft_id": "d1"}, "analyst")
    denied(make_harness().check(c), Step.SCOPES, "missing_scope")


def test_step3_researcher_cannot_read_cv():
    denied(make_harness().check(call(agent="researcher")), Step.SCOPES, "missing_scope")


def _send(**kw) -> ToolCall:
    return call("send_application_email", {"draft_id": "d1"}, "application", **kw)


def test_step3_send_without_approval_token_is_denied():
    denied(make_harness().check(_send()), Step.SCOPES, "approval_required")


def test_step3_send_with_rejected_approval_token_is_denied():
    h = make_harness(FakeVerifier(ok=False))
    denied(h.check(_send(approval_token="good-approval")), Step.SCOPES, "approval_invalid")


def test_step3_default_verifier_denies_every_approval_token():
    # until the approval service exists, nothing can be approved
    d = make_harness().check(_send(approval_token="good-approval"))
    denied(d, Step.SCOPES, "approval_invalid")


def test_step3_send_with_valid_approval_token_is_allowed():
    h = make_harness(FakeVerifier(ok=True))
    assert h.check(_send(approval_token="good-approval")).allowed


def test_step3_wrong_approval_token_is_denied():
    h = make_harness(FakeVerifier(ok=True))
    denied(h.check(_send(approval_token="other")), Step.SCOPES, "approval_invalid")


# ---- step 3: the user's scopes (the agent acts on behalf of a user) ---------------------------


def test_step3_user_without_the_scope_is_denied_even_if_the_agent_has_it():
    # the application agent holds email:send, but carol does not
    c = call(
        "send_application_email",
        {"draft_id": "d1"},
        "application",
        user_id="carol",
        user_key="carol-key",
        approval_token="good-approval",
    )
    d = make_harness(FakeVerifier(ok=True)).check(c)
    denied(d, Step.SCOPES, "user_missing_scope")
    assert "carol" in d.denial.message and "email:send" in d.denial.message


def test_step3_agent_scope_is_checked_before_the_user_scope():
    # carol lacks the scope AND the analyst lacks it: the agent side is reported first
    c = call(
        "send_application_email",
        {"draft_id": "d1"},
        "analyst",
        user_id="carol",
        user_key="carol-key",
    )
    denied(make_harness().check(c), Step.SCOPES, "missing_scope")


def test_step3_user_with_the_scope_and_a_capable_agent_is_allowed():
    c = _send(approval_token="good-approval")
    assert make_harness(FakeVerifier(ok=True)).check(c).allowed


def test_step3_principal_carries_both_scope_sets():
    p = make_harness().check(call(user_id="carol", user_key="carol-key")).principal
    assert p.agent_scopes == frozenset({"cv:read"}) and p.user_scopes == frozenset({"cv:read"})


def test_step3_user_with_no_scopes_defined_can_do_nothing():
    h = make_harness()
    h.authenticator._users.keys["dan-key"] = "dan"  # authenticates, but has no scopes
    denied(h.check(call(user_id="dan", user_key="dan-key")), Step.SCOPES, "user_missing_scope")


# ---- denial format and registry ---------------------------------------------------------------


def test_denial_dict_is_what_the_agent_sees():
    d = make_harness().check(call(user_key="nope")).denial.to_dict()
    assert d["error"] == "denied_by_harness" and d["step"] == "auth" and d["code"] == "bad_user_key"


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
