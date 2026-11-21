"""How the Logs page draws a tool call: its six harness steps as a row of status badges.

The backend decides what each step's status is (src/backend/harness/trace.py); this only draws it.
"""

import json
import re
from datetime import datetime

import streamlit as st

ICONS = {
    "passed": ":material/check:",
    "denied": ":material/block:",
    "pending_approval": ":material/hourglass_top:",
    "not_reached": ":material/remove:",
    "error": ":material/error:",
}
COLORS = {
    "passed": "green",
    "denied": "red",
    "pending_approval": "orange",
    "not_reached": "gray",
    "error": "red",
}
MAX_ARGS_CHARS = 200


def plain(text: str) -> str:
    """Markdown-escape a string we did not write (tool names, details, arguments), so it
    cannot draw a link, an image or coloured text in the page."""
    return re.sub(r"([\\`*_{}\[\]()#+!|<>~:$-])", r"\\\1", text)


def clock(ts: str) -> str:
    """An ISO timestamp as the viewer's local time of day."""
    return datetime.fromisoformat(ts).astimezone().strftime("%H:%M:%S")


APPROVAL_COLORS = {"pending": "orange", "used": "green", "rejected": "red", "expired": "gray"}
APPROVAL_TEXT = {
    "pending": "waiting for your answer",
    "used": "approved and used",
    "rejected": "you said no",
    "expired": "ran out of time",
}


def minute(ts: str) -> str:
    """An ISO timestamp as the viewer's local 'YYYY-MM-DD HH:MM' (what the Created filter offers).
    ISO text of the same length sorts in time order, so two of these compare as strings."""
    return datetime.fromisoformat(ts).astimezone().strftime("%Y-%m-%d %H:%M")


def is_problem(item: dict) -> bool:
    """A call the harness refused or paused, whose tool failed, or an approval that was not used."""
    if item["kind"] == "approval":
        return item["status"] in ("rejected", "expired")
    return item["decision"] == "deny" or item["result"] not in (None, "ok")


def verdict(call: dict) -> str:
    stopped = next(
        (s for s in call["steps"] if s["status"] in ("denied", "pending_approval")), None
    )
    if stopped and stopped["status"] == "pending_approval":
        return ":orange[waiting for your approval]"
    if stopped:
        return f":red[refused at {stopped['label'].lower()}]"
    if call["result"] not in (None, "ok"):
        return ":red[allowed, but the tool failed]"
    return ":green[allowed]"


def where(item: dict) -> str:
    """Which chat an item belongs to, for the lists that mix chats."""
    chat = item.get("session_id") or item.get("trace_id")
    return f" · :gray[chat {chat}]" if chat else " · :gray[no chat recorded]"


def show_approval(row: dict, with_chat: bool = False) -> None:
    payload = row["payload"]
    with st.container(border=True):
        st.markdown(
            f"**approval → {plain(row['tool'])}** · "
            f":{APPROVAL_COLORS[row['status']]}[{APPROVAL_TEXT[row['status']]}]"
            f" · :gray[{clock(row['ts'])}]" + (where(row) if with_chat else "")
        )
        st.caption(
            f"To {plain(str(payload.get('to', '?')))}: {plain(str(payload.get('subject', '')))}"
        )


def show_tool_call(call: dict, with_chat: bool = False) -> None:
    with st.container(border=True):
        st.markdown(
            f"**{plain(call['agent'])} → {plain(call['tool'])}** · {verdict(call)}"
            f" · :gray[{clock(call['ts'])}]" + (where(call) if with_chat else "")
        )
        with st.container(horizontal=True):
            for number, step in enumerate(call["steps"], start=1):
                st.badge(
                    f"{number}. {step['label']}",
                    icon=ICONS[step["status"]],
                    color=COLORS[step["status"]],
                )
        for step in call["steps"]:
            if step["detail"] and step["status"] != "not_reached":
                st.caption(f"{step['label']}: {plain(step['detail'])}")
        if call["args"]:
            st.caption("Arguments: " + plain(json.dumps(call["args"])[:MAX_ARGS_CHARS]))
