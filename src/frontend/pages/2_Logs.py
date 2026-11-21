"""Logs page: what you and the agents said, what the tool harness decided on every tool call, and
the approvals you were asked for, each placed in the chat it belongs to.

Filters at the top: session, user and creation date. The user is the API key's user and cannot be
changed (the backend only ever returns your own records), so that field is shown, not editable.
Each tool call shows the six harness steps (arguments, who is calling, permission, rate limit,
audit log, running the tool): which passed, and where a refused call was stopped.
"""

from datetime import datetime

import streamlit as st

from src.frontend.client import BackendClient
from src.frontend.logview import is_problem, minute, show_approval, show_tool_call

ALL, ANY_TIME = "All chats", "Any time"

st.title("Logs")
client = BackendClient()


try:
    chats = client.list_chats()
    user = chats[0]["user"] if chats else ""

    with st.container(border=True):
        left, middle, right = st.columns([3, 2, 2])
        toggles = st.columns(2)
        with_approval = toggles[1].toggle("Only sessions with an approval")
        only_problems = toggles[0].toggle(
            "Only refused, paused or failed calls (and unused approvals)"
        )
        asked_in = {a["trace_id"] for a in client.list_approvals() if a["trace_id"]}
        by_id = {
            c["session_id"]: c for c in chats if not with_approval or c["session_id"] in asked_in
        }
        current = st.session_state.get("chat_session")
        options = [ALL, *by_id]
        session = left.selectbox(
            "Session",
            options,
            index=options.index(current) if current in by_id else 0,
            help="Type to search by session id.",
        )
        if session == ALL:
            items = client.recent_tool_calls(200) + client.list_approvals()
            items.sort(key=lambda i: datetime.fromisoformat(i["ts"]), reverse=True)
            log = {"truncated": False}
        else:
            log = client.chat_log(session)
            items = log["timeline"]
        times = sorted({minute(i["ts"]) for i in items}, reverse=True)
        picked = middle.selectbox(
            "Created", [ANY_TIME, *times], help="Show records from this date and time on."
        )
        right.text_input("User", value=user, disabled=True, help="You only see your own records.")

    if session == ALL:
        st.caption("All chats, newest first (the latest 200 tool calls).")
    else:
        st.caption(f"Chat `{session}` with `{by_id[session]['agent']}`, oldest first.")
    if log["truncated"]:
        st.caption("Only the newest tool calls of this chat are shown.")

    shown = 0
    for item in items:
        if picked != ANY_TIME and minute(item["ts"]) < picked:
            continue
        if item["kind"] == "message":
            if not only_problems:
                shown += 1
                with st.chat_message(item["role"]):
                    st.text(item["text"])  # a record: shown as written, not as markdown
        elif not only_problems or is_problem(item):
            shown += 1
            if item["kind"] == "approval":
                show_approval(item, with_chat=session == ALL)
            else:
                show_tool_call(item, with_chat=session == ALL)
    if not shown:
        st.info("Nothing matches these filters.")
except Exception as e:  # noqa: BLE001
    st.error(f"Backend call failed: {e}")
