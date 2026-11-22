"""GET /logs/...: the caller's own record of what the agents did and said (read only).

Two sources, nothing new is stored for this:
  - the chat itself, from the session store (`data/sessions.db`): what the user wrote and what the
    agent answered. Only the text is shown. Tool results are left out on purpose: they can hold
    whole documents or reports, and the Logs page is for what happened, not for re-reading them.
  - the audit log (`app.db`): every tool call with the harness's decision, shown as the six steps
    (harness/trace.py). Audit rows carry the chat's session id as `trace_id`, so one chat is one
    timeline, including the calls of the scoring pipeline and the Research agent it started.
The user is always the API key's user; another user's chat is "not found".
"""

import json
import re
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query, Request

from src.backend.api.ai import AIRuntime, runtime
from src.backend.api.approvals import item as approval_item
from src.backend.api.files import current_user
from src.backend.harness.audit import AuditLog
from src.backend.harness.trace import steps_of
from src.backend.services.approvals import SqliteApprovalStore
from src.config import settings

router = APIRouter(prefix="/logs", tags=["logs"])
TITLE_CHARS = 60
_TOOL_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat()


def _text_of(event) -> str:
    """The words in an event; function calls, results and hidden thoughts are not words."""
    parts = event.content.parts if event.content and event.content.parts else []
    return " ".join(p.text for p in parts if p.text and not p.thought).strip()


def _messages(session) -> list[dict]:
    out = []
    for event in session.events:
        text = _text_of(event)
        if text:
            role = "user" if event.author == "user" else "assistant"
            out.append({"kind": "message", "ts": _iso(event.timestamp), "role": role, "text": text})
    return out


def _tool_call(row: dict) -> dict:
    return {
        "kind": "tool_call",
        "ts": row["ts"],
        "session_id": row["trace_id"],  # the chat it ran in (None for older rows)
        "agent": row["agent_id"],
        # an unknown tool is audited under whatever name the model gave it: never show that raw
        "tool": row["tool"] if _TOOL_NAME.fullmatch(row["tool"]) else "(unknown tool)",
        "args": json.loads(row["args"]),  # already redacted when it was written
        "decision": row["decision"],
        "code": row["code"],
        "result": row["result_status"],
        "latency_ms": row["latency_ms"],
        "steps": steps_of(row),
    }


def _read_audit(read) -> tuple[list[dict], bool]:
    """`read(audit)` returns (rows, truncated); the rows come back as tool-call items."""
    audit = AuditLog(settings.app_db)
    try:
        rows, truncated = read(audit)
        return [_tool_call(r) for r in rows], truncated
    finally:
        audit.close()


def _read_approvals(user: str, session_id: str) -> list[dict]:
    store = SqliteApprovalStore(settings.app_db)
    try:
        return [approval_item(r) for r in store.list_for_user(user, trace_id=session_id)]
    finally:
        store.close()


async def _load(rt: AIRuntime, user: str, agent: str, session_id: str):
    return await rt.sessions.get_session(
        app_name=rt.runners[agent].app_name, user_id=user, session_id=session_id
    )


async def _find_chat(rt: AIRuntime, user: str, session_id: str):
    for agent in rt.runners:
        session = await _load(rt, user, agent, session_id)
        if session is not None:
            return agent, session
    raise HTTPException(404, "chat not found")


@router.get("/chats")
async def chats(request: Request) -> list[dict]:
    """The caller's chats, newest first: id, agent, last activity and the first words they wrote."""
    rt, user = runtime(request), current_user()
    found = []
    for agent, runner in rt.runners.items():
        listed = await rt.sessions.list_sessions(app_name=runner.app_name, user_id=user)
        for item in listed.sessions:
            found.append((item.last_update_time, agent, item.id))
    out = []
    for updated, agent, session_id in sorted(found, reverse=True)[: settings.limits.log_max_chats]:
        session = await _load(rt, user, agent, session_id)
        first = next((m["text"] for m in _messages(session) if m["role"] == "user"), "")
        out.append(
            {
                "session_id": session_id,
                "user": user,
                "agent": agent,
                "created": _iso(session.events[0].timestamp if session.events else updated),
                "last_update": _iso(updated),
                "title": first[:TITLE_CHARS] or "(no message yet)",
            }
        )
    return out


@router.get("/chats/{session_id}")
async def chat_log(session_id: str, request: Request) -> dict:
    """One chat as a timeline: the messages and the harness's decision on every tool call.
    At most the newest `limits.log_max_calls_per_chat` tool calls; `truncated` says older ones were left out."""
    rt, user = runtime(request), current_user()
    if not (len(session_id) == 32 and all(c in "0123456789abcdef" for c in session_id)):
        raise HTTPException(404, "chat not found")
    agent, session = await _find_chat(rt, user, session_id)
    calls, truncated = _read_audit(
        lambda a: a.for_trace(user, session_id, settings.limits.log_max_calls_per_chat)
    )
    approvals = _read_approvals(user, session_id)
    timeline = sorted(
        _messages(session) + calls + approvals,
        key=lambda item: datetime.fromisoformat(item["ts"]),
    )
    return {
        "session_id": session_id,
        "user": user,
        "agent": agent,
        "timeline": timeline,
        "truncated": truncated,
    }


@router.get("/tool-calls")
def tool_calls(limit: int = Query(100, ge=1, le=500)) -> list[dict]:
    """The caller's latest tool calls from any chat (also older ones not tied to a chat)."""
    user = current_user()
    return _read_audit(lambda a: (a.recent(user, limit), False))[0]
