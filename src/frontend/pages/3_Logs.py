"""Logs page: what you and the agents said, and what the tool harness decided on every tool call.

Each tool call shows the six harness steps (arguments, who is calling, permission, rate limit, audit
log, running the tool): which passed, and where a refused call was stopped. Only your own chats and
calls are listed.
"""

import streamlit as st

from src.frontend.client import BackendClient
from src.frontend.logview import clock, is_problem, show_tool_call

st.title("Logs")
st.caption("What was said, and what the tool harness decided on every tool call.")
client = BackendClient()

view = st.segmented_control("View", ["By chat", "Recent tool calls"], default="By chat")
only_problems = st.toggle("Only refused, paused or failed calls")

try:
    if view == "Recent tool calls":
        calls = client.recent_tool_calls()
        if only_problems:
            calls = [c for c in calls if is_problem(c)]
        if not calls:
            st.info("No tool calls to show.")
        for call in calls:
            show_tool_call(call)
    else:
        chats = client.list_chats()
        if not chats:
            st.info("No chats yet. Start one on the Chat page.")
            st.stop()
        by_id = {c["session_id"]: c for c in chats}
        ids = list(by_id)
        current = st.session_state.get("chat_session")
        choice = st.selectbox(
            "Chat",
            ids,
            index=ids.index(current) if current in ids else 0,
            format_func=lambda i: (
                f"{by_id[i]['title']} · {by_id[i]['agent']} · {clock(by_id[i]['last_update'])} · {i[:6]}"
            ),
        )
        log = client.chat_log(choice)
        if log["truncated"]:
            st.caption("Only the newest tool calls of this chat are shown.")
        for item in log["timeline"]:
            if item["kind"] == "message":
                if not only_problems:
                    with st.chat_message(item["role"]):
                        st.text(item["text"])  # a record: shown as written, not as markdown
            elif not only_problems or is_problem(item):
                show_tool_call(item)
except Exception as e:  # noqa: BLE001
    st.error(f"Backend call failed: {e}")
