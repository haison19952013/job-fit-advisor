"""Memory page: what the advisor remembers about you from earlier chats, and the only place to
delete it. The advisor saves a short note when you tell it something lasting about yourself (your
background, what you prefer); it cannot delete one."""

from datetime import datetime

import httpx
import streamlit as st

from src.frontend.client import BackendClient

st.set_page_config(page_title="Memory", page_icon=":material/psychology:")
st.title("Memory")
st.caption(
    "Short notes the advisor saved from what you told it. It uses them in later chats. "
    "Delete any note you do not want kept."
)
client = BackendClient()

try:
    notes = client.list_notes()
except httpx.HTTPStatusError as e:
    if e.response.status_code == 503:
        st.info("Long-term memory is not running (is Qdrant up? see src/deployment/compose.yaml).")
        st.stop()
    st.error(f"Could not load your notes: {e}")
    st.stop()
except Exception as e:  # noqa: BLE001 - show any backend failure on the page
    st.error(f"Could not load your notes: {e}")
    st.stop()

if not notes:
    st.info(
        "Nothing saved yet. Tell the advisor about your background or what you are looking for."
    )

for note in notes:
    with st.container(border=True):
        text, action = st.columns([6, 1], vertical_alignment="center")
        saved = datetime.fromtimestamp(note["created_at"]).strftime("%Y-%m-%d %H:%M")
        text.markdown(f"{note['note']}")
        text.caption(f"{note['kind']} · saved {saved}")
        if action.button("Delete", key=f"del-{note['id']}"):
            client.delete_note(note["id"])
            st.rerun()
