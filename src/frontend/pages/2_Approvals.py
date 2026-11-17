import streamlit as st

from src.frontend.client import BackendClient

st.title("Approvals")
client = BackendClient()

if st.button("Create demo approval"):
    client.create_approval(
        "send_application_email",
        {"recipient": "jobs@example-corp.test", "body": "Dear team, I'd like to apply."},
    )

try:
    pending = client.list_approvals("pending")
except Exception as e:  # noqa: BLE001
    st.error(f"Backend call failed: {e}")
    st.stop()

if not pending:
    st.info("No pending approvals.")
for a in pending:
    with st.container(border=True):
        st.subheader(a["action"])
        st.json(a["payload"])
        c1, c2 = st.columns(2)
        if c1.button("Approve", key=f"ok-{a['id']}"):
            client.decide(a["id"], "approved")
            st.rerun()
        if c2.button("Reject", key=f"no-{a['id']}"):
            client.decide(a["id"], "rejected")
            st.rerun()
