"""What `GET /readyz` reports: is the backend ready for a real chat, not only alive (`/healthz`).

Each check is {"name", "ok", "detail"}. The backend is ready when all are ok. Long-term memory is
"warming" while the embedding model loads in the background (minutes on the very first start).
"""

import sqlite3

from src.backend.services.database import check_file
from src.backend.services.vector_memory import notes
from src.config import settings


def _writable(path: str) -> str | None:
    """None if a write transaction can be opened on the SQLite file, else the reason."""
    try:
        con = sqlite3.connect(path, timeout=2)
        try:
            con.execute("BEGIN IMMEDIATE")
            con.rollback()
        finally:
            con.close()
    except sqlite3.Error as e:
        return str(e)
    return None


def _check(name: str, problem: str | None, detail: str) -> dict:
    return {"name": name, "ok": problem is None, "detail": problem or detail}


def readiness(agents: list[str]) -> dict:
    checks = [
        _check("agents", None if agents else "no agent is served", ", ".join(agents)),
        # the layout check reads only; a file made by another layout is reported, never opened
        _check(
            "app database", check_file(settings.app_db) or _writable(settings.app_db), "writable"
        ),
        _check("session database", _writable(settings.session_db), "writable"),
    ]
    if not notes.enabled:
        checks.append(_check("long-term memory", None, "off (qdrant_url is empty)"))
    elif notes.store is not None:
        checks.append(_check("long-term memory", None, "ready"))
    else:
        why = notes.error or "still loading the embedding model"
        checks.append(_check("long-term memory", f"not ready: {why}", ""))
    return {"ready": all(c["ok"] for c in checks), "checks": checks}
