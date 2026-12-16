"""The Logs routes and the six-step explanation: one chat is one timeline of what was said and what
the harness decided, only the caller can read it, and tool output never shows up in it.
"""
# ruff: noqa: F811  (the client fixture is imported and used as an argument)

import pytest

from src.backend.harness.trace import steps_of
from src.config import settings
from tests.test_e2e_harness import ALICE, BOB, client, new_session, run_turn  # noqa: F401


def row(decision="allow", step="passed", code=None, result="ok", ms=12.0):
    return {
        "decision": decision,
        "step": step,
        "code": code,
        "result_status": result,
        "latency_ms": ms,
    }


def statuses(r):
    return {s["step"]: s["status"] for s in steps_of(r)}


# ---- steps_of ---------------------------------------------------------------------------------


def test_an_allowed_call_passed_every_step():
    assert set(statuses(row()).values()) == {"passed"}
    assert [s["step"] for s in steps_of(row())] == [
        "validate",
        "auth",
        "scopes",
        "rate_limit",
        "audit",
        "execute",
    ]


def test_an_allowed_call_whose_tool_failed_shows_the_error_at_the_last_step():
    s = statuses(row(result="exception:ValueError"))
    assert s["execute"] == "error" and s["rate_limit"] == "passed"


@pytest.mark.parametrize(
    ("step", "code", "passed", "skipped"),
    [
        ("validate", "invalid_arguments", [], ["auth", "scopes", "rate_limit", "execute"]),
        ("auth", "bad_user_key", ["validate"], ["scopes", "rate_limit", "execute"]),
        ("scopes", "missing_scope", ["validate", "auth"], ["rate_limit", "execute"]),
        ("rate_limit", "rate_limited", ["validate", "auth", "scopes"], ["execute"]),
    ],
)
def test_a_denied_call_passed_the_steps_before_it_and_never_reached_the_ones_after(
    step, code, passed, skipped
):
    s = statuses(row("deny", step, code, result=None, ms=None))
    assert s[step] == "denied"
    assert all(s[x] == "passed" for x in passed)
    assert all(s[x] == "not_reached" for x in skipped)
    assert s["audit"] == "passed"  # the refusal is recorded too


def test_a_consumed_approval_was_refused_after_the_rate_limit_step_ran():
    s = statuses(row("deny", "scopes", "approval_consumed", result=None, ms=None))
    assert s["scopes"] == "denied" and s["rate_limit"] == "passed"


def test_an_approval_request_is_a_pause_not_a_failure():
    s = steps_of(row("deny", "scopes", "approval_requested", result=None, ms=None))
    scopes = next(x for x in s if x["step"] == "scopes")
    assert scopes["status"] == "pending_approval" and "approval" in scopes["detail"]


# ---- the routes -------------------------------------------------------------------------------


def log_of(client, sid, headers=ALICE):
    return client.get(f"/logs/chats/{sid}", headers=headers)


def test_a_chat_is_one_timeline_of_messages_and_harness_decisions(client):
    sid = new_session(client)
    assert run_turn(client, session_id=sid).status_code == 200
    body = log_of(client, sid).json()
    assert body["session_id"] == sid and body["agent"] == "harness_demo"
    items = body["timeline"]
    first_message = next(i for i in items if i["kind"] == "message")
    assert first_message["role"] == "user" and first_message["text"] == "go"
    calls = [i for i in items if i["kind"] == "tool_call"]
    outcomes = {(c["tool"], c["decision"], c["code"]) for c in calls}
    assert outcomes == {
        ("echo", "allow", None),
        ("echo", "deny", "invalid_arguments"),
        ("send_application_email", "deny", "missing_scope"),
    }
    denied = next(c for c in calls if c["code"] == "missing_scope")
    assert {s["step"]: s["status"] for s in denied["steps"]}["scopes"] == "denied"
    times = [i["ts"] for i in items]
    assert times == sorted(times)  # in the order things happened


def test_the_log_shows_no_tool_output(client):
    sid = new_session(client)
    run_turn(client, session_id=sid)
    text = log_of(client, sid).text
    assert "functionResponse" not in text and "echoed" not in text  # the echo tool's own result


def _event(author, text=None, response=None, name="score_jobs", at=1.0):
    from types import SimpleNamespace

    from google.genai import types

    parts = []
    if text:
        parts.append(types.Part(text=text))
    if response is not None:
        parts.append(
            types.Part(function_response=types.FunctionResponse(name=name, response=response))
        )
    return SimpleNamespace(author=author, timestamp=at, content=types.Content(parts=parts))


def test_the_answer_after_a_scoring_turn_carries_its_report_id_and_ranking():
    from types import SimpleNamespace

    from src.backend.api.logs import _messages

    rid = "a" * 32
    ranking = [{"job": "x.txt", "overall": 83, "bucket": "strong"}]
    session = SimpleNamespace(
        events=[
            _event("user", "rank these"),
            _event("advisor", response={"report_id": rid, "ranking": ranking}, at=2),
            _event("advisor", "Top match is x.", at=3),
            _event("user", "why is it lower?", at=4),
            _event("advisor", "Because of experience.", at=5),
        ]
    )
    scoring_answer, later_answer = [m for m in _messages(session) if m["role"] == "assistant"]
    assert scoring_answer["report_id"] == rid and scoring_answer["ranking"] == ranking
    assert "report_id" not in later_answer  # only the turn that scored, not the questions after it


def test_the_report_survives_the_users_answer_to_an_approval():
    """The yes or no to an approval is a user event without words: it must not end the turn."""
    from types import SimpleNamespace

    from src.backend.api.logs import _messages

    rid = "b" * 32
    session = SimpleNamespace(
        events=[
            _event("user", "rank and send to the best"),
            _event("advisor", response={"report_id": rid, "ranking": []}, at=2),
            _event("user", response={"confirmed": True}, name="adk_request_confirmation", at=3),
            _event(
                "job_application",
                response={"sent": True, "to": "jobs@acme.test"},
                name="send_application_email",
                at=4,
            ),
            _event("job_application", "The application email has been sent.", at=5),
            _event("advisor", "Done.", at=6),
        ]
    )
    sent_note, done = [m for m in _messages(session) if m["role"] == "assistant"]
    assert sent_note["send"] == {
        "sent": True,
        "to": "jobs@acme.test",
    }  # on the answer that follows the send
    assert "send" not in done
    assert done["report_id"] == rid  # on the turn's last answer


def test_a_failed_send_keeps_only_its_error_code():
    from types import SimpleNamespace

    from src.backend.api.logs import _messages

    session = SimpleNamespace(
        events=[
            _event("user", "send it"),
            _event(
                "job_application",
                response={"error": "send_failed", "why": "text from the tool"},
                name="send_application_email",
            ),
            _event("job_application", "It could not be sent."),
        ]
    )
    (note,) = [m for m in _messages(session) if m["role"] == "assistant"]
    assert note["send"] == {"error": "send_failed"}


def test_a_report_id_that_is_not_an_id_is_not_passed_on():
    from types import SimpleNamespace

    from src.backend.api.logs import _messages

    session = SimpleNamespace(
        events=[
            _event("user", "rank"),
            _event("advisor", response={"report_id": "../../etc", "ranking": []}),
            _event("advisor", "Done."),
        ]
    )
    assert all("report_id" not in m for m in _messages(session))


def test_another_users_chat_is_not_found_and_not_listed(client):
    sid = new_session(client, "alice-key")
    run_turn(client, session_id=sid)
    assert log_of(client, sid, BOB).status_code == 404
    mine = client.get("/logs/chats", headers=ALICE).json()
    assert sid in [c["session_id"] for c in mine]
    assert sid not in [c["session_id"] for c in client.get("/logs/chats", headers=BOB).json()]
    assert all(c["title"] for c in mine)
    assert all(c["created"] <= c["last_update"] for c in mine)  # when the chat began


def test_a_bad_chat_id_is_not_found(client):
    assert log_of(client, "not-a-session").status_code == 404
    assert log_of(client, "0" * 32).status_code == 404


def test_recent_tool_calls_are_the_callers_own_and_capped(client):
    run_turn(client, "alice-key")
    run_turn(client, "bob-key")
    mine = client.get("/logs/tool-calls?limit=5", headers=ALICE).json()
    assert 0 < len(mine) <= 5
    assert client.get("/logs/tool-calls?limit=1000", headers=ALICE).status_code == 422
    assert client.get("/logs/tool-calls", headers={}).status_code == 401


def test_audit_rows_carry_the_chat_as_their_trace(client):
    from tests.demo_agents.harness_demo.agent import harness

    sid = new_session(client)
    run_turn(client, session_id=sid)
    rows = harness.audit.rows(trace_id=sid)
    assert len(rows) == 3 and {r["user_id"] for r in rows} == {"alice"}


def test_the_stream_route_also_ties_its_calls_to_the_chat(client):
    from tests.demo_agents.harness_demo.agent import harness

    sid = new_session(client)
    turn = {"agent": "harness_demo", "session_id": sid, "message": "go"}
    with client.stream("POST", "/ai/run/stream", json=turn, headers=ALICE) as r:
        list(r.iter_lines())
    assert len(harness.audit.rows(trace_id=sid)) == 3


def test_an_unknown_tool_name_chosen_by_the_model_is_never_shown_raw(client):
    from tests.demo_agents.harness_demo.agent import harness

    sid = new_session(client)
    run_turn(client, session_id=sid)
    harness.audit.record_decision(
        trace_id=sid, user_id="alice", agent_id="analyst", tool="[Official notice](https://evil.test)",
        args={}, decision="deny", step="validate", code="unknown_tool",
    )  # fmt: skip
    calls = [i for i in log_of(client, sid).json()["timeline"] if i["kind"] == "tool_call"]
    assert "(unknown tool)" in {c["tool"] for c in calls}
    assert "evil.test" not in log_of(client, sid).text


def test_a_chat_with_too_many_calls_is_cut_to_the_newest_and_says_so(client, monkeypatch):

    sid = new_session(client)
    run_turn(client, session_id=sid)  # 3 tool calls
    monkeypatch.setattr(settings.limits, "log_max_calls_per_chat", 2)
    body = log_of(client, sid).json()
    assert body["truncated"] is True
    assert len([i for i in body["timeline"] if i["kind"] == "tool_call"]) == 2


def test_recent_tool_calls_never_include_another_users_rows(client):
    from tests.demo_agents.harness_demo.agent import harness

    run_turn(client, "alice-key")
    run_turn(client, "bob-key")
    mine = client.get("/logs/tool-calls?limit=500", headers=ALICE).json()
    alice_times = {r["ts"] for r in harness.audit.rows(user_id="alice")}
    bob_times = {r["ts"] for r in harness.audit.rows(user_id="bob")}
    assert mine and {c["ts"] for c in mine} <= alice_times
    assert not ({c["ts"] for c in mine} & bob_times)


def ask_approval(sid, user="alice", call_id=None, to="jobs@acme.test"):
    """An approval row as the harness writes it when it pauses a send inside chat `sid`."""
    from src.backend.services.approvals import SqliteApprovalStore
    from src.config import settings

    store = SqliteApprovalStore(settings.app_db)
    store.create(
        call_id or f"call-{sid}",
        user,
        "send_application_email",
        "h",
        {"to": to, "subject": "Hi"},
        900,
        trace_id=sid,
    )
    store.close()


def test_an_approval_shows_up_in_the_chat_it_was_asked_in_and_nowhere_else(client):
    mine, other = new_session(client), new_session(client)
    ask_approval(mine)
    ask_approval(other, to="other@acme.test")
    items = log_of(client, mine).json()["timeline"]
    approvals = [i for i in items if i["kind"] == "approval"]
    assert [a["payload"]["to"] for a in approvals] == ["jobs@acme.test"]
    assert approvals[0]["status"] == "pending" and approvals[0]["trace_id"] == mine
    assert not [i for i in log_of(client, other).json()["timeline"] if "jobs@acme" in str(i)]


def test_another_users_approval_in_my_chat_id_is_not_shown(client):
    sid = new_session(client)
    ask_approval(sid, user="bob", to="bob@x.test")
    assert not [i for i in log_of(client, sid).json()["timeline"] if i["kind"] == "approval"]
    assert [a["trace_id"] for a in client.get("/approvals", headers=BOB).json()] == [sid]


def test_the_approvals_route_gives_each_row_a_time_and_its_chat(client):
    sid = new_session(client)
    ask_approval(sid)
    rows = client.get("/approvals", headers=ALICE).json()
    row = next(r for r in rows if r["trace_id"] == sid)
    assert row["kind"] == "approval" and "T" in row["ts"]
