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
from src.frontend.logview import clock, day, is_problem, show_approval, show_tool_call

ALL = "All chats"

st.title("Logs")
client = BackendClient()


def in_range(ts: str, picked: tuple) -> bool:
    """Is this ISO timestamp on a picked day? One picked day means just that day; none, any day."""
    if not picked:
        return True
    return picked[0] <= day(ts) <= picked[-1]


try:
    chats = client.list_chats()
    user = chats[0]["user"] if chats else ""

    with st.container(border=True):
        left, middle, right = st.columns([3, 2, 2])
        by_id = {c["session_id"]: c for c in chats}
        current = st.session_state.get("chat_session")
        options = [ALL, *by_id]
        session = left.selectbox(
            "Session",
            options,
            index=options.index(current) if current in by_id else 0,
            format_func=lambda i: (
                i
                if i == ALL
                else f"{clock(by_id[i]['last_update'])} · {by_id[i]['agent']} · "
                f"{by_id[i]['title']} · {i[:8]}"
            ),
            help="Type to search by id or by the first words of the chat.",
        )
        picked = middle.date_input("Created", value=(), help="Pick a day, or a first and last day.")
        right.text_input("User", value=user, disabled=True, help="You only see your own records.")
        only_problems = st.toggle("Only refused, paused or failed calls (and unused approvals)")

    if session == ALL:
        items = client.recent_tool_calls(200) + client.list_approvals()
        items.sort(key=lambda i: datetime.fromisoformat(i["ts"]), reverse=True)
        st.caption("All chats, newest first (the latest 200 tool calls).")
        log = {"truncated": False}
    else:
        log = client.chat_log(session)
        items = log["timeline"]
        st.caption(f"Chat `{session}` with `{by_id[session]['agent']}`, oldest first.")
    if log["truncated"]:
        st.caption("Only the newest tool calls of this chat are shown.")

    shown = 0
    for item in items:
        if not in_range(item["ts"], picked):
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
