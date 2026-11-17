import streamlit as st

from src.frontend.client import BackendClient

st.set_page_config(page_title="Job-Fit Advisor", layout="wide")
st.title("Candidate Job-Fit Advisor")
st.write("Use the pages in the sidebar. Experiment build: Approvals round-trip and a /run button.")

if st.button("Run agent (/run)"):
    try:
        events = BackendClient().run("demo-user", "go")
        st.success(f"/run returned {len(events)} events")
        st.json(events)
    except Exception as e:  # noqa: BLE001 - show any backend failure to the user
        st.error(f"Backend call failed: {e}")
