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


def is_problem(call: dict) -> bool:
    """A call the harness refused or paused, or whose tool failed."""
    return call["decision"] == "deny" or call["result"] not in (None, "ok")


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


def show_tool_call(call: dict) -> None:
    with st.container(border=True):
        st.markdown(
            f"**{plain(call['agent'])} → {plain(call['tool'])}** · {verdict(call)}"
            f" · :gray[{clock(call['ts'])}]"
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
