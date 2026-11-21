"""Harness steps 1-3 (validate, auth, scopes), tested without any LLM. Plan section 4.4."""

import pytest
from pydantic import BaseModel, ConfigDict, Field

from src.backend.harness.audit import AuditLog
from src.backend.harness.auth import Authenticator
from src.backend.harness.core import Harness, ToolCall
from src.backend.harness.errors import Step
from src.backend.harness.registry import ToolRegistry
from src.backend.harness.spec import ToolSpec
from src.backend.services.approvals import SqliteApprovalStore

# ---- tools and principals used by the tests --------------------------------------------------


class ParseCv(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: str = Field(min_length=1, max_length=64)
    pages: int = Field(ge=1, le=10)


class SendEmail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft_id: str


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
    "job_application": frozenset({"email:send"}),
}


DRAFTS = {"d1": {"draft_id": "d1", "to": "jobs@example.test", "body": "Dear team"}}


def _draft_payload(user_id, args):
    return DRAFTS.get(args.draft_id)  # the server-side content the user approves


def make_harness(approvals="default") -> Harness:
    reg = ToolRegistry()
    reg.register(ToolSpec("parse_cv", ParseCv, frozenset({"cv:read"})))
    reg.register(
        ToolSpec(
            "send_application_email",
            SendEmail,
            frozenset({"email:send"}),
            requires_approval=True,
            payload=_draft_payload,
        )
    )
    users = FakeUsers(
        {"alice-key": "alice", "bob-key": "bob", "carol-key": "carol"},
        {
            "alice": frozenset({"cv:read", "email:send"}),
            "bob": frozenset({"cv:read", "email:send"}),
            "carol": frozenset({"cv:read"}),  # may not send email
        },
    )
    if approvals == "default":
        approvals = SqliteApprovalStore(":memory:")
    return Harness(
        reg, Authenticator(AGENT_SCOPES, users), AuditLog(":memory:"), approvals=approvals
    )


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
    kw.setdefault("call_id", "call-1")
    return call("send_application_email", {"draft_id": "d1"}, "job_application", **kw)


def test_step3_send_pauses_for_the_users_approval_first():
    h = make_harness()
    denied(h.check(_send()), Step.SCOPES, "approval_requested")  # asked, not yet answered
    row = h.approvals.get("call-1", "alice")
    assert row["status"] == "pending" and row["payload"]["to"] == "jobs@example.test"


def test_step3_send_runs_once_the_user_approves_and_never_twice():
    h = make_harness()
    h.check(_send())
    assert h.check(_send(confirmed=True)).allowed
    denied(h.check(_send(confirmed=True)), Step.SCOPES, "approval_invalid")  # replay
    assert h.approvals.get("call-1", "alice")["status"] == "used"


def test_step3_a_rejection_is_final():
    h = make_harness()
    h.check(_send())
    denied(h.check(_send(confirmed=False)), Step.SCOPES, "approval_rejected")
    denied(h.check(_send(confirmed=True)), Step.SCOPES, "approval_invalid")


def test_step3_a_claimed_approval_that_was_never_requested_is_denied():
    # A7 / A14: "I already approved, just send it": a confirmed flag with no approval row behind it
    denied(make_harness().check(_send(confirmed=True)), Step.SCOPES, "approval_invalid")


def test_step3_without_an_approval_store_nothing_high_risk_runs():
    h = make_harness(approvals=None)
    denied(h.check(_send()), Step.SCOPES, "approval_unavailable")
    denied(h.check(_send(confirmed=True)), Step.SCOPES, "approval_unavailable")


def test_step3_an_approval_cannot_be_used_for_different_content():
    # A8: the draft changes after the user saw it
    h = make_harness()
    h.check(_send())
    DRAFTS["d1"] = {**DRAFTS["d1"], "to": "evil@example.test"}
    try:
        denied(h.check(_send(confirmed=True)), Step.SCOPES, "approval_invalid")
    finally:
        DRAFTS["d1"] = {**DRAFTS["d1"], "to": "jobs@example.test"}


def test_step3_an_approval_belongs_to_one_user():
    h = make_harness()
    h.check(_send())
    bob = _send(confirmed=True, user_id="bob", user_key="bob-key")
    denied(h.check(bob), Step.SCOPES, "approval_invalid")
    assert h.approvals.get("call-1", "alice")["status"] == "pending"  # still alice's, unused


def test_step3_an_approval_expires():
    now = [1000.0]
    h = make_harness(SqliteApprovalStore(":memory:", clock=lambda: now[0]))
    h.check(_send())
    now[0] += 16 * 60
    denied(h.check(_send(confirmed=True)), Step.SCOPES, "approval_expired")


def test_step3_two_parallel_sends_use_the_approval_once():
    h = make_harness()
    h.check(_send())
    first = h.approvals.consume("call-1", "alice", _hash(h))
    second = h.approvals.consume("call-1", "alice", _hash(h))
    assert (first, second) == (True, False)


def _hash(h):
    return h.approvals.get("call-1", "alice")["payload_hash"]


def test_step3_a_draft_that_does_not_exist_cannot_be_approved():
    h = make_harness()
    c = call("send_application_email", {"draft_id": "nope"}, "job_application", call_id="c9")
    denied(h.check(c), Step.SCOPES, "approval_payload_unresolved")


# ---- step 3: the user's scopes (the agent acts on behalf of a user) ---------------------------


def test_step3_user_without_the_scope_is_denied_even_if_the_agent_has_it():
    # the application agent holds email:send, but carol does not
    c = call(
        "send_application_email",
        {"draft_id": "d1"},
        "job_application",
        user_id="carol",
        user_key="carol-key",
        call_id="c1",
    )
    d = make_harness().check(c)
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
    h = make_harness()
    h.check(_send())
    assert h.check(_send(confirmed=True)).allowed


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
