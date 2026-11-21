"""Approvals page: the history of what you were asked to approve and how it ended.

Approving happens on the Candidate page, right where the email is drafted; this page only lists.
"""

import streamlit as st

from src.frontend.client import BackendClient

st.title("Approvals")
try:
    rows = BackendClient().list_approvals()
except Exception as e:  # noqa: BLE001
    st.error(f"Backend call failed: {e}")
    st.stop()

if not rows:
    st.info("No approval requests yet.")
for a in rows:
    with st.container(border=True):
        p = a["payload"]
        st.write(f"**{a['tool']}**: {a['status']}")
        st.write(f"To {p.get('to', '?')}: {p.get('subject', '')}")
        chat = a.get("trace_id")
        st.caption(f"Chat {chat[:8]} (see the Logs page)" if chat else "No chat recorded")
