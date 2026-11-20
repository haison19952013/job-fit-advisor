"""Candidate page: upload a CV and job descriptions, get the ranked report, apply with approval."""

import streamlit as st

from src.frontend.client import REPORT_ID, BackendClient

st.set_page_config(page_title="Job-Fit Advisor", layout="wide")
st.title("Candidate Job-Fit Advisor")
client = BackendClient()
state = st.session_state

# ---- 1. upload and score ------------------------------------------------------------------------
st.header("1. Your CV and the jobs")
cv = st.file_uploader("CV (PDF or text)", type=["pdf", "txt"], key="cv")
jds = st.file_uploader(
    "Job descriptions (up to 10)", type=["pdf", "txt"], accept_multiple_files=True, key="jds"
)
if st.button("Score my fit", disabled=not (cv and jds)):
    try:
        with st.spinner("Reading and scoring... (about 15 seconds per job)"):
            cv_file = client.upload(cv.name, cv.getvalue(), "cv")
            jd_files = {j.name: client.upload(j.name, j.getvalue(), "jd") for j in jds}
            answer = client.score(cv_file, list(jd_files.values()))
        found = REPORT_ID.search(answer)
        if found:
            state.report = client.get_report(found.group(1))
            state.jd_files = jd_files
            state.pop("apply", None)
        else:
            st.error(answer or "No answer from the backend.")
    except Exception as e:  # noqa: BLE001 - show any backend failure to the user
        st.error(f"Backend call failed: {e}")

if state.get("report"):
    st.markdown(state.report)

    # ---- 2. apply (the agent drafts; nothing is sent until you approve) ---------------------
    st.header("2. Apply")
    job = st.selectbox("Job", list(state.jd_files))
    if st.button("Draft and send my application"):
        try:
            with st.spinner("Drafting..."):
                state.apply = {**client.start_apply(state.jd_files[job]), "job": job}
        except Exception as e:  # noqa: BLE001
            st.error(f"Backend call failed: {e}")

    apply = state.get("apply")
    if apply and apply.get("confirmation"):
        request = apply["confirmation"]
        approval = next(
            (a for a in client.list_approvals() if a["id"] == request["approval_id"]), None
        )
        with st.container(border=True):
            st.subheader("Waiting for your approval")
            if approval:
                p = approval["payload"]
                st.write(f"**To:** {p['to']}")
                st.write(f"**Subject:** {p['subject']}")
                st.text(p["body"])
            ok, no = st.columns(2)
            for label, answer, col in (("Approve and send", True, ok), ("Reject", False, no)):
                if col.button(label, key=f"{label}-{request['call_id']}"):
                    apply["result"] = client.answer_approval(
                        apply["session_id"], request["call_id"], answer
                    )
                    apply["confirmation"] = None
                    st.rerun()
    elif apply:
        st.info(apply.get("result") or apply.get("text") or "Done.")
