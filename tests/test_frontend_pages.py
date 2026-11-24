"""Streamlit pages against the real backend app (in-process, through the client), plus the client's
parsing of the events the backend returns."""

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

import src.frontend.client as fc
from src.backend.app import app
from src.backend.services.approvals import SqliteApprovalStore
from src.config import settings
from src.paths import FRONTEND_DIR


@pytest.fixture
def backend(tmp_path, monkeypatch):
    path = str(tmp_path / "t.db")
    monkeypatch.setattr(settings, "app_db", path)
    api = TestClient(app, headers={"X-API-Key": "alice-key"})

    class InProcess(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            r = api.request(
                request.method,
                request.url.path,
                params=dict(request.url.params),
                content=request.content,
                headers={
                    "content-type": "application/json",
                    "x-api-key": request.headers["x-api-key"],
                },
            )
            return httpx.Response(r.status_code, content=r.content, headers=r.headers)

    orig = fc.BackendClient.__init__
    monkeypatch.setattr(
        fc.BackendClient,
        "__init__",
        lambda self, base_url=fc.BASE_URL, transport=None: orig(
            self, "http://test", InProcess(), api_key="alice-key"
        ),
    )
    return SqliteApprovalStore(path)


def test_the_chat_page_greets_and_waits_for_a_message(backend):
    at = AppTest.from_file(str(FRONTEND_DIR / "Chat.py"), default_timeout=30).run()
    assert not at.exception
    assert "Attach your CV" in at.chat_message[0].markdown[0].value
    assert at.session_state.chat_session is None  # no backend session until the first message


def test_the_client_finds_the_approval_request_in_a_run():
    events = [
        {"content": {"parts": [{"text": "drafting"}]}},
        {
            "content": {
                "parts": [
                    {
                        "functionCall": {
                            "name": "adk_request_confirmation",
                            "id": "adk-1",
                            "args": {"toolConfirmation": {"payload": {"approval_id": "call-9"}}},
                        }
                    }
                ]
            }
        },
    ]
    assert fc.find_confirmation(events) == {"call_id": "adk-1", "approval_id": "call-9"}
    assert fc.find_confirmation([{"content": {"parts": [{"text": "hi"}]}}]) is None
    assert fc.last_text(events) == "drafting"


def test_the_client_reads_the_chat_turn_tool_results():
    def tool(name, response):
        return {"content": {"parts": [{"functionResponse": {"name": name, "response": response}}]}}

    events = [
        tool("score_jobs", {"report_id": "r" * 32, "ranking": []}),
        tool("prepare_application", {"ready": True, "jd_file": "j.txt", "job": "Backend"}),
        {"content": {"parts": [{"text": "Here you go"}]}},
    ]
    results = fc.tool_results(events)
    assert results["score_jobs"]["report_id"] == "r" * 32
    assert results["prepare_application"]["jd_file"] == "j.txt"
    assert fc.advisor_reply(events)["apply_name"] == "Backend"
    assert fc.advisor_reply(events)["confirmation"] is None  # nothing is waiting for approval
    # a turn the model answered with nothing but an error says so, instead of "(no answer)"
    blocked = [{"author": "advisor", "errorCode": "PROHIBITED_CONTENT"}]
    assert fc.advisor_reply(blocked)["error"] == "PROHIBITED_CONTENT"
    assert fc.advisor_reply([*blocked, *events])["error"] is None  # it did answer in the end
    # a paused turn carries the approval request the page must show
    ask = {
        "content": {
            "parts": [
                {
                    "functionCall": {
                        "name": "adk_request_confirmation",
                        "id": "c1",
                        "args": {"toolConfirmation": {"payload": {"approval_id": "a1"}}},
                    }
                }
            ]
        }
    }
    assert fc.advisor_reply([*events, ask])["confirmation"] == {
        "call_id": "c1",
        "approval_id": "a1",
    }


def test_streamed_events_show_which_tool_runs_and_when_it_finishes():
    call = {"content": {"parts": [{"functionCall": {"name": "score_jobs", "id": "1", "args": {}}}]}}
    result = {"content": {"parts": [{"functionResponse": {"name": "score_jobs", "response": {}}}]}}
    assert fc.steps_of(call) == [("call", "score_jobs")]
    assert fc.steps_of(result) == [("result", "score_jobs")]
    assert fc.steps_of({"content": {"parts": [{"text": "hi"}]}}) == []
    assert fc.steps_of({}) == []


def test_the_client_streams_run_sse_events_to_the_callback_in_order():
    import json

    events = [
        {
            "content": {
                "parts": [{"functionCall": {"name": "list_my_files", "id": "1", "args": {}}}]
            }
        },
        {"content": {"parts": [{"text": "All set"}]}},
    ]
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/ai/run/stream"
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = fc.BackendClient("http://test", httpx.MockTransport(handler), "k")
    got = client._run("advisor", "s1", "hi", seen.append)
    assert got == events and seen == events


# ---- the Logs page ----------------------------------------------------------------------------


@pytest.fixture
def logged_chat(backend):
    """A chat of alice's with two tool calls in the audit log: one allowed, one refused."""
    from src.backend.harness.audit import AuditLog

    made = TestClient(app).post(
        "/ai/sessions", json={"agent": "advisor"}, headers={"X-API-Key": "alice-key"}
    )
    sid = made.json()["session_id"]
    audit = AuditLog(settings.app_db)
    ok = audit.record_decision(
        trace_id=sid, user_id="alice", agent_id="advisor", tool="list_my_files", args={},
        decision="allow", step="passed",
    )  # fmt: skip
    audit.record_result(ok, "ok", 12.0)
    audit.record_decision(
        trace_id=sid, user_id="alice", agent_id="advisor", tool="send_application_email",
        args={"draft_id": "d1"}, decision="deny", step="scopes", code="missing_scope",
    )  # fmt: skip
    audit.close()
    return sid


def open_logs(chat):
    """The Logs page with `chat` picked in the selector (the default is the newest chat, which in a
    test can be another test's chat created within the same clock tick)."""
    at = AppTest.from_file(str(FRONTEND_DIR / "pages" / "2_Logs.py"), default_timeout=30).run()
    return at.selectbox[0].set_value(chat).run()


def page_text(at):
    """What the page shows, without the markdown escapes (a name like list_my_files is escaped)."""
    raw = " ".join(m.value for m in at.markdown) + " " + " ".join(c.value for c in at.caption)
    return raw.replace("\\", "")


def test_the_logs_page_shows_the_six_steps_of_each_tool_call(logged_chat):
    at = open_logs(logged_chat)
    assert not at.exception
    text = page_text(at)
    assert "advisor → list_my_files" in text and ":green[allowed]" in text
    assert "advisor → send_application_email" in text and "refused at permission" in text
    assert "the agent does not hold the permission" in text  # the reason, in plain words


def test_the_logs_page_can_show_only_the_problems(logged_chat):
    at = open_logs(logged_chat)
    at.toggle[0].set_value(True).run()
    text = page_text(at)
    assert "send_application_email" in text and "list_my_files" not in text


def test_the_recent_calls_view_lists_the_users_own_calls(logged_chat):
    at = open_logs("All chats")
    assert not at.exception
    text = page_text(at)
    assert "send_application_email" in text and f"chat {logged_chat[:8]}" in text


def test_the_logs_page_shows_the_approval_inside_its_chat(logged_chat):
    from src.backend.services.approvals import SqliteApprovalStore

    store = SqliteApprovalStore(settings.app_db)
    payload = {"to": "jobs@acme.test", "subject": "Application"}
    store.create("c1", "alice", "send_application_email", "h", payload, 900, trace_id=logged_chat)
    store.close()
    text = page_text(open_logs(logged_chat))
    assert "approval → send_application_email" in text and "waiting for your answer" in text
    assert "jobs@acme.test" in text


def test_the_logs_page_filters_by_time_and_always_shows_the_fixed_user(logged_chat):
    at = open_logs(logged_chat)
    assert at.text_input[0].value == "alice" and at.text_input[0].disabled
    assert "list_my_files" in page_text(at)
    stamps = at.selectbox[1].options
    assert stamps[0] == "Any time" and all(len(x) == 16 for x in stamps[1:])  # YYYY-MM-DD HH:MM
    at.selectbox[1].set_value(stamps[1]).run()  # the newest record's minute: still shown
    assert "list_my_files" in page_text(at)


def test_text_we_did_not_write_cannot_draw_a_link_or_colour_in_the_logs():
    from src.frontend.logview import plain

    escaped = plain("[Official notice](https://evil.test) :red[x] ![i](https://e.test/p.png)")
    # every markdown-active character is preceded by a backslash, so none is left bare
    for char in "[]():!":
        assert all(escaped[i - 1] == "\\" for i, c in enumerate(escaped) if c == char and i > 0), (
            char
        )
        assert not escaped.startswith(char)


def test_the_logs_page_can_list_only_sessions_that_have_an_approval(logged_chat):
    from src.backend.services.approvals import SqliteApprovalStore

    at = open_logs(logged_chat)
    assert logged_chat in at.selectbox[0].options  # no approval yet, but listed
    at.toggle[1].set_value(True).run()
    assert logged_chat not in at.selectbox[0].options
    store = SqliteApprovalStore(settings.app_db)
    store.create("c9", "alice", "send_application_email", "h", {}, 900, trace_id=logged_chat)
    store.close()
    at.run()
    assert logged_chat in at.selectbox[0].options


# ---- leaving the Chat page while the advisor works --------------------------------------------


def chat_with_pending(monkeypatch, last_turn):
    monkeypatch.setattr(fc.BackendClient, "last_turn", lambda self, session_id: last_turn)
    at = AppTest.from_file(str(FRONTEND_DIR / "Chat.py"), default_timeout=30)
    at.session_state["messages"] = [{"role": "user", "text": "score these"}]
    at.session_state["chat_session"] = at.session_state["pending"] = "s" * 32
    return at.run()


def reply(text="Ranked: Acme first.", report_id=None):
    return {"text": text, "report_id": report_id, "confirmation": None, "apply_name": None}


def test_the_chat_page_shows_the_answer_that_finished_while_the_user_was_away(backend, monkeypatch):
    at = chat_with_pending(monkeypatch, {"running": False, "reply": reply()})
    assert not at.exception
    assert any("Ranked: Acme first." in m.value for m in at.markdown)
    assert at.session_state.pending is None  # the message has its answer now


def test_the_chat_page_waits_when_the_advisor_is_still_working(backend, monkeypatch):
    at = chat_with_pending(monkeypatch, {"running": True, "reply": reply("")})
    assert not at.exception
    assert any("Still working" in m.value for m in at.markdown)
    assert at.session_state.pending == "s" * 32
    assert at.chat_input[0].disabled  # no second message while one is being answered


def test_the_chat_page_says_so_when_the_turn_ended_without_an_answer(backend, monkeypatch):
    at = chat_with_pending(monkeypatch, {"running": False, "reply": reply("")})
    assert any("ended without an answer" in m.value for m in at.markdown)
    assert at.session_state.pending is None


# ---- new session and earlier chats --------------------------------------------------------------


def test_new_session_clears_the_page_and_the_next_message_starts_a_chat(backend):
    at = AppTest.from_file(str(FRONTEND_DIR / "Chat.py"), default_timeout=30)
    at.session_state["messages"] = [{"role": "user", "text": "hello"}]
    at.session_state["chat_session"] = "s" * 32
    at.run()
    next(b for b in at.sidebar.button if b.label == "New session").click().run()
    assert not at.exception
    assert at.session_state.chat_session is None
    assert "Attach your CV" in at.chat_message[0].markdown[0].value  # the greeting again


def test_an_earlier_chat_can_be_opened_and_continued(backend, monkeypatch):
    chat = fc.BackendClient().new_chat()
    monkeypatch.setattr(
        fc.BackendClient,
        "chat_messages",
        lambda self, sid: [{"role": "user", "text": "score my CV"}],
    )
    at = AppTest.from_file(str(FRONTEND_DIR / "Chat.py"), default_timeout=30).run()
    assert not at.exception
    opened = [b for b in at.sidebar.button if b.key == f"chat-{chat}"]
    assert opened  # the chat is listed
    opened[0].click().run()
    assert not at.exception
    assert at.session_state.chat_session == chat
    assert any("score my CV" in m.value for m in at.markdown)


def test_chat_messages_keep_only_the_words():
    timeline = {
        "timeline": [
            {"kind": "message", "role": "user", "text": "hi"},
            {"kind": "tool_call", "tool": "score_jobs"},
            {"kind": "message", "role": "assistant", "text": "hello"},
        ]
    }

    class Stub(fc.BackendClient):
        def chat_log(self, session_id):
            return timeline

    assert Stub().chat_messages("x") == [
        {"role": "user", "text": "hi"},
        {"role": "assistant", "text": "hello"},
    ]


# ---- the Memory page ----------------------------------------------------------------------------


def test_the_memory_page_lists_my_notes_and_deletes_one(backend):
    from src.backend.services import vector_memory as vm

    store = vm.MemoryNotes(vm.HashEmbedder())
    vm.set_store(store)
    try:
        store.add("alice", "background", "Backend developer", None)
        store.add("bob", "background", "Bob's private note", None)
        at = AppTest.from_file(
            str(FRONTEND_DIR / "pages" / "3_Memory.py"), default_timeout=30
        ).run()
        assert not at.exception
        shown = " ".join(m.value for m in at.markdown)
        assert "Backend developer" in shown and "Bob's private note" not in shown
        at.button[0].click().run()
        assert store.list("alice") == []
        assert len(store.list("bob")) == 1  # only my own note was touched
    finally:
        vm.set_store(None)


def test_the_memory_page_says_so_when_memory_is_not_running(backend):
    from src.backend.services import vector_memory as vm

    vm.set_store(None)
    at = AppTest.from_file(str(FRONTEND_DIR / "pages" / "3_Memory.py"), default_timeout=30).run()
    assert not at.exception
    assert "not running" in at.info[0].value


# ---- next-step buttons ----------------------------------------------------------------------


def test_the_client_returns_the_buttons_the_advisor_offered():
    steps = [{"label": "Open the report", "query": "Show me the full report"}]
    events = [
        {
            "content": {
                "parts": [
                    {
                        "functionResponse": {
                            "name": "suggest_next_steps",
                            "response": {"steps": steps},
                        }
                    }
                ]
            }
        },
        {"content": {"parts": [{"text": "Done"}]}},
    ]
    assert fc.advisor_reply(events)["suggestions"] == steps
    assert fc.advisor_reply([{"content": {"parts": [{"text": "Hi"}]}}])["suggestions"] == []


def test_clicking_a_next_step_sends_its_message(backend, monkeypatch):
    sent = []
    monkeypatch.setattr(
        fc.BackendClient,
        "chat_turn",
        lambda self, sid, text, on_event=None: sent.append(text) or reply("Here is the report."),
    )
    at = AppTest.from_file(str(FRONTEND_DIR / "Chat.py"), default_timeout=30)
    steps = [{"label": "Open the report", "query": "Show me the full report"}]
    at.session_state["messages"] = [
        {"role": "user", "text": "score"},
        {"role": "assistant", "text": "Ranked.", "suggestions": steps},
    ]
    at.session_state["chat_session"] = "s" * 32
    at.run()
    button = next(b for b in at.button if b.label == "Open the report")
    assert button.help == "Show me the full report"  # the label cannot hide what is sent
    button.click().run()
    assert not at.exception
    assert sent == ["Show me the full report"]
    assert any(
        m["role"] == "user" and m["text"] == "Show me the full report"
        for m in at.session_state.messages
    )
    assert not [b for b in at.button if b.label == "Open the report"]  # gone once used


def test_only_the_latest_reply_offers_buttons(backend):
    at = AppTest.from_file(str(FRONTEND_DIR / "Chat.py"), default_timeout=30)
    steps = [{"label": "Open the report", "query": "Show me the full report"}]
    at.session_state["messages"] = [
        {"role": "assistant", "text": "old", "suggestions": steps},
        {"role": "user", "text": "next"},
        {"role": "assistant", "text": "new"},
    ]
    at.run()
    assert not [b for b in at.button if b.label == "Open the report"]
