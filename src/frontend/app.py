"""Chat page: talk to the advisor, attach a CV and job descriptions, get the report and apply."""

import re

import streamlit as st

from src.frontend.client import BackendClient

st.set_page_config(page_title="Job-Fit Advisor", page_icon=":material/work:", layout="centered")
st.title("Job-fit advisor")
st.caption(
    "Attach your CV and the job descriptions to the chat, then ask me to score them. "
    "I never send an email without your approval."
)

client = BackendClient()
state = st.session_state
state.setdefault("messages", [])
state.setdefault("chat_session", None)

GREETING = (
    "Hi! Attach your CV and one or more job descriptions (PDF or text) and tell me what you "
    "need, for example *score these jobs for me*."
)
CV_HINT = re.compile(r"cv|resume|curriculum", re.IGNORECASE)


def kind_of(name: str, choice: str) -> str:
    if choice != "Auto":
        return "cv" if choice == "CV" else "jd"
    return "cv" if CV_HINT.search(name) else "jd"


def show_approval(message: dict, index: int) -> None:
    """The approval card: what would be sent, and the only place that can approve it."""
    apply = message["apply"]
    request, payload = apply.get("confirmation"), apply.get("payload")
    with st.container(border=True):
        if request and payload:
            st.markdown(f"**Waiting for your approval** to apply to *{apply['job']}*")
            st.write(f"**To:** {payload['to']}")
            st.write(f"**Subject:** {payload['subject']}")
            st.text(payload["body"])
            ok, no = st.columns(2)
            for label, answer, column in (("Approve and send", True, ok), ("Reject", False, no)):
                if column.button(label, key=f"{label}-{index}", width="stretch"):
                    apply["result"] = client.answer_approval(
                        apply["session_id"], request["call_id"], answer
                    )
                    apply["confirmation"] = None
                    st.rerun()
        else:
            st.markdown(apply.get("result") or apply.get("text") or "No draft was produced.")


if not state.messages:
    state.messages.append({"role": "assistant", "text": GREETING})

for index, message in enumerate(state.messages):
    with st.chat_message(message["role"]):
        st.markdown(message["text"])
        if message.get("report"):
            with st.expander("Full report", expanded=True):
                st.markdown(message["report"])
        if message.get("apply"):
            show_approval(message, index)

attach_as = st.segmented_control(
    "Attached files are",
    ["Auto", "CV", "Job description"],
    default="Auto",
    help="Auto treats a file with cv, resume or curriculum in its name as your CV.",
)
submission = st.chat_input(
    "Message the advisor", accept_file="multiple", file_type=["pdf", "txt"], submit_mode="disable"
)

if submission:
    text, notes = submission.text or "", []
    try:
        for f in submission.files or []:
            kind = kind_of(f.name, attach_as or "Auto")
            client.upload(f.name, f.getvalue(), kind)
            notes.append(f"{'CV' if kind == 'cv' else 'job description'}: {f.name}")
        shown = (
            text + ("\n\n" if text and notes else "") + "".join(f"- attached {n}\n" for n in notes)
        )
        state.messages.append({"role": "user", "text": shown or "(empty message)"})
        sent = (text or "I attached files.") + "".join(f"\n[attached {n}]" for n in notes)
        if state.chat_session is None:
            state.chat_session = client.new_chat()
        with st.spinner("Working... scoring takes about 15 seconds per job"):
            turn = client.chat_turn(state.chat_session, sent)
            reply = {"role": "assistant", "text": turn["text"] or "(no answer)"}
            if turn["report_id"]:
                reply["report"] = client.get_report(turn["report_id"])
            if turn["apply_jd"]:
                started = client.start_apply(turn["apply_jd"])
                request = started["confirmation"]
                approval = next(
                    (
                        a
                        for a in client.list_approvals()
                        if request and a["id"] == request["approval_id"]
                    ),
                    None,
                )
                reply["apply"] = {
                    **started,
                    "job": turn["apply_name"] or "this job",
                    "payload": approval["payload"] if approval else None,
                }
        state.messages.append(reply)
    except Exception as e:  # noqa: BLE001 - show any backend failure in the chat
        state.messages.append({"role": "assistant", "text": f"Something went wrong: {e}"})
    st.rerun()
