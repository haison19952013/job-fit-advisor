"""Chat page: talk to the advisor, attach a CV and job descriptions, get the report and apply."""  # noqa: N999 (Streamlit names the sidebar tab after this file)

import re
import time
from datetime import datetime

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
state.setdefault("pending", None)  # the chat whose latest message has no reply on the page yet

GREETING = (
    "Hi! Attach your CV and one or more job descriptions (PDF or text) and tell me what you "
    "need, for example *score these jobs for me*."
)
STEP_LABELS = {  # what the agent is doing, in words (shown while a tool runs)
    "list_my_files": "Checking your files",
    "score_jobs": "Scoring your CV against the jobs (about 15 seconds per job)",
    "get_report": "Reading the report",
    "memory_read": "Looking at your earlier scores",
    "remember": "Saving a note about you",
    "recall": "Looking at your notes",
    "researcher": "Researching the company (about 20 seconds)",
    "google_search_agent": "Searching the web (Google)",
    "web_search": "Searching the web (Tavily)",
    "fetch_url": "Reading a web page",
    "get_company_profile": "Checking the company database",
    "prepare_application": "Checking the job can be applied to",
    "job_application": "Preparing your application",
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


def queue_message(text: str) -> None:
    state.queued = text


def show_suggestions(steps: list[dict], index: int) -> None:
    """Next steps the advisor offered, under its latest reply. A click sends the message as if
    typed; the full message is the hover text so the label cannot hide what is sent."""
    for i, step in enumerate(steps):
        st.button(
            step["label"],
            key=f"next-{index}-{i}",
            help=step["query"],
            icon=":material/arrow_forward:",
            type="tertiary",
            on_click=queue_message,
            args=(step["query"],),
        )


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
        if message.get("suggestions") and index == len(state.messages) - 1 and not state.pending:
            show_suggestions(message["suggestions"], index)


def build_reply(turn: dict, session_id: str, steps: list[str], seconds: int | None) -> dict:
    """The assistant message for an advisor reply: the report under it, and, when the Application
    agent paused the turn, its draft waiting for the user's approval (answered in the same chat)."""
    waiting = "I wrote your application. Please check the draft below and approve or reject it."
    failed = f"The model returned no answer ({turn.get('error')}). Please try again or rephrase."
    reply = {
        "role": "assistant",
        "text": turn["text"]
        or (waiting if turn["confirmation"] else failed if turn.get("error") else "(no answer)"),
    }
    if turn["report_id"]:
        reply["report"] = client.get_report(turn["report_id"])
    request = turn["confirmation"]
    if request:
        approval = next(
            (a for a in client.list_approvals() if a["id"] == request["approval_id"]), None
        )
        reply["apply"] = {
            "session_id": session_id,
            "text": turn["text"],
            "confirmation": request,
            "job": turn["apply_name"] or "this job",
            "payload": approval["payload"] if approval else None,
        }
    if turn.get("suggestions"):
        reply["suggestions"] = turn["suggestions"]
    if seconds is not None:
        reply["seconds"], reply["steps"] = seconds, steps
    return reply


@st.fragment(run_every=3)
def keep_waiting() -> None:
    """The page was left while the advisor worked; the backend carried on. Check every few
    seconds and rerun the page once the reply is there."""
    st.markdown(":shimmer[Still working on your last message...]")
    try:
        if not client.last_turn(state.pending)["running"]:
            st.rerun()
    except Exception:  # noqa: BLE001 - the page body below reports a backend failure
        st.rerun()


def pick_up_pending() -> None:
    """Show the answer to a message sent before the page was left (the backend finished it)."""
    try:
        last = client.last_turn(state.pending)
        if last["running"]:
            with st.chat_message("assistant"):
                keep_waiting()
            return
        turn = last["reply"]
        if not turn["text"] and not turn["report_id"] and not turn["confirmation"]:
            reply = {
                "role": "assistant",
                "text": "That message ended without an answer (the server may have restarted "
                "or the turn took too long). Please ask again.",
            }
        else:
            reply = build_reply(turn, state.pending, [], None)
    except Exception as e:  # noqa: BLE001 - show any backend failure in the chat
        reply = {"role": "assistant", "text": f"Something went wrong: {e}"}
    state.pending = None
    state.messages.append(reply)
    st.rerun()


def new_session() -> None:
    """Leave this chat (it stays in the backend and on the Logs page) and start a fresh one on the
    next message."""
    state.messages, state.chat_session, state.pending = [], None, None


def open_chat(session_id: str) -> None:
    """Show an earlier chat again and carry on in it. A turn still running is picked up as after
    leaving the page; a paused approval request comes back as its card."""
    try:
        messages = client.chat_messages(session_id)
        last = client.last_turn(session_id)
    except Exception as e:  # noqa: BLE001 - show any backend failure in the chat
        state.messages = [{"role": "assistant", "text": f"Could not open that chat: {e}"}]
        state.chat_session = state.pending = None
        return
    state.messages, state.chat_session = messages, session_id
    state.pending = session_id if last["running"] else None
    if last["reply"]["confirmation"] and not last["running"]:
        try:
            state.messages.append(build_reply(last["reply"], session_id, [], None))
        except Exception as e:  # noqa: BLE001
            state.messages.append({"role": "assistant", "text": f"Something went wrong: {e}"})


RECENT_CHATS = 10
CHAT_LIST_STYLE = (  # chat names on the left, as in a list
    "<style>.st-key-chatlist button { justify-content: flex-start; }</style>"
)


def show_sidebar() -> None:
    with st.sidebar:
        st.button(
            "New session",
            icon=":material/add:",
            on_click=new_session,
            disabled=bool(state.pending),
            width="stretch",
        )
        try:
            chats = [c for c in client.list_chats() if c["agent"] == "advisor"]
        except Exception:  # noqa: BLE001 - the page itself reports a backend failure
            chats = []
        if chats:
            st.caption("Recent chats")
        st.html(CHAT_LIST_STYLE)
        with st.container(key="chatlist"):
            for chat in chats[:RECENT_CHATS]:
                current = chat["session_id"] == state.chat_session
                created = datetime.fromisoformat(chat["created"]).astimezone()  # local time
                st.button(
                    created.strftime("%d %b, %H:%M"),  # a chat is named by when it was created
                    key=f"chat-{chat['session_id']}",
                    help=chat["title"],  # the first words, on hover
                    icon=":material/chat_bubble:" if current else ":material/chat_bubble_outline:",
                    type="secondary" if current else "tertiary",
                    on_click=open_chat,
                    args=(chat["session_id"],),
                    disabled=bool(state.pending) or current,
                    width="stretch",
                )


if state.pending:
    pick_up_pending()
show_sidebar()

attach_as = st.segmented_control(
    "Attached files are",
    ["Auto", "CV", "Job description"],
    default="Auto",
    help="Auto treats a file with cv, resume or curriculum in its name as your CV.",
)
submission = st.chat_input(
    "Message the advisor",
    accept_file="multiple",
    file_type=["pdf", "txt"],
    submit_mode="disable",
    disabled=bool(state.pending),
)

queued = state.pop("queued", None)  # a next-step button was clicked: send its message
if submission or queued:
    text, notes = (queued or submission.text or ""), []
    try:
        if state.chat_session is None:  # the files are attached to this chat, so it exists first
            state.chat_session = client.new_chat()
        for f in (submission.files if submission and not queued else None) or []:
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
        # If the user leaves this page now, the backend still finishes the turn; `pending` is how
        # the page finds the answer again (pick_up_pending).
        state.pending = state.chat_session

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
                reply = build_reply(turn, state.chat_session, steps, None)
                for step in running.values():
                    step.update(state="complete")  # a paused approval has no result to wait for
                reply["seconds"] = round(time.perf_counter() - began)
                reply["steps"] = steps
                status.update(label=f"Worked for {reply['seconds']} s", state="complete")
        state.messages.append(reply)
    except Exception as e:  # noqa: BLE001 - show any backend failure in the chat
        state.messages.append({"role": "assistant", "text": f"Something went wrong: {e}"})
    state.pending = None
    st.rerun()
