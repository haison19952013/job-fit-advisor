"""Chat page: talk to the advisor, attach a CV and job descriptions, get the report and apply."""  # noqa: N999 (Streamlit names the sidebar tab after this file)

import re
import time

import streamlit as st

from src.frontend.client import BackendClient, steps_of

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
STEP_LABELS = {  # what the agent is doing, in words (shown while a tool runs)
    "list_my_files": "Checking your files",
    "score_jobs": "Scoring your CV against the jobs (about 15 seconds per job)",
    "get_report": "Reading the report",
    "memory_read": "Looking at your earlier scores",
    "research_company": "Researching the company (about 20 seconds)",
    "google_search_agent": "Searching the web",
    "fetch_url": "Reading a web page",
    "get_company_profile": "Checking the company database",
    "prepare_application": "Checking the job can be applied to",
    "get_application_context": "Reading the job details",
    "draft_application_email": "Writing the draft email",
    "send_application_email": "Asking for your approval",
    "adk_request_confirmation": "Waiting for your approval",
}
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
        if message.get("steps"):
            with st.expander(f"Worked for {message['seconds']} s", type="compact"):
                st.markdown("\n".join(f"- {step}" for step in message["steps"]))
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
        if state.chat_session is None:  # the files are attached to this chat, so it exists first
            state.chat_session = client.new_chat()
        for f in submission.files or []:
            kind = kind_of(f.name, attach_as or "Auto")
            client.upload(f.name, f.getvalue(), kind, state.chat_session)
            notes.append(f"{'CV' if kind == 'cv' else 'job description'}: {f.name}")
        shown = (
            text + ("\n\n" if text and notes else "") + "".join(f"- attached {n}\n" for n in notes)
        )
        state.messages.append({"role": "user", "text": shown or "(empty message)"})
        with st.chat_message("user"):
            st.markdown(state.messages[-1]["text"])
        sent = (text or "I attached files.") + "".join(f"\n[attached {n}]" for n in notes)

        steps: list[str] = []  # what the agent did, shown live and kept with the reply
        running: dict = {}
        began = time.perf_counter()

        def on_event(event: dict) -> None:
            for kind, tool in steps_of(event):
                label = STEP_LABELS.get(tool, tool.replace("_", " "))
                if kind == "call" and tool not in running:
                    running[tool] = st.status(label, type="step")
                    steps.append(label)
                elif kind == "result" and tool in running:
                    running[tool].update(state="complete")

        with st.chat_message("assistant"):  # noqa: SIM117
            with st.status(":shimmer[Thinking]", type="compact") as status:
                turn = client.chat_turn(state.chat_session, sent, on_event=on_event)
                reply = {"role": "assistant", "text": turn["text"] or "(no answer)"}
                if turn["report_id"]:
                    reply["report"] = client.get_report(turn["report_id"])
                if turn["apply_jd"]:
                    started = client.start_apply(turn["apply_jd"], on_event=on_event)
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
                for step in running.values():
                    step.update(state="complete")  # a paused approval has no result to wait for
                reply["seconds"] = round(time.perf_counter() - began)
                reply["steps"] = steps
                status.update(label=f"Worked for {reply['seconds']} s", state="complete")
        state.messages.append(reply)
    except Exception as e:  # noqa: BLE001 - show any backend failure in the chat
        state.messages.append({"role": "assistant", "text": f"Something went wrong: {e}"})
    st.rerun()
