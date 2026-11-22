"""Step 5: audit log. Append-only SQLite table; every allow and every deny is one row.

Arguments are stored redacted (secrets masked, emails and phone numbers masked, long text
truncated) next to a hash of the original arguments, so a row can be matched to a call without
keeping personal data in the log. Append-only is enforced by triggers in the database: rows can
not be deleted, and their identifying columns can not change. Only the outcome columns
(`result_status`, `latency_ms`, `cost`) are filled in once, after the tool has run.
"""

import hashlib
import json
import re
import sqlite3
import threading
from datetime import UTC, datetime
from typing import Any

from src.config import settings

SENSITIVE_KEY = re.compile(
    r"pass(word)?|secret|token|api[_-]?key|authorization|credential|ssn|card", re.IGNORECASE
)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
PHONE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
PERSONAL_KEYS = frozenset({"note", "quote"})  # arguments of the memory tools

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    trace_id TEXT,
    user_id TEXT,
    agent_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    args_hash TEXT NOT NULL,
    args TEXT NOT NULL,
    decision TEXT NOT NULL,
    step TEXT NOT NULL,
    code TEXT,
    result_status TEXT,
    latency_ms REAL,
    cost REAL
);
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_immutable BEFORE UPDATE ON audit
WHEN OLD.result_status IS NOT NULL
  OR NEW.id IS NOT OLD.id OR NEW.ts IS NOT OLD.ts OR NEW.trace_id IS NOT OLD.trace_id
  OR NEW.user_id IS NOT OLD.user_id OR NEW.agent_id IS NOT OLD.agent_id
  OR NEW.tool IS NOT OLD.tool OR NEW.args_hash IS NOT OLD.args_hash
  OR NEW.args IS NOT OLD.args OR NEW.decision IS NOT OLD.decision
  OR NEW.step IS NOT OLD.step OR NEW.code IS NOT OLD.code
BEGIN SELECT RAISE(ABORT, 'audit rows are immutable'); END;
"""


def redact(value: Any, key: str = "") -> Any:
    """Return a copy of `value` that is safe to store in a log."""
    if key and SENSITIVE_KEY.search(key):
        return "[REDACTED]"
    if key in PERSONAL_KEYS and isinstance(value, str):
        # What the user said about themselves (long-term memory notes): the log cannot delete rows,
        # and the user can delete the note, so the log keeps only a fingerprint.
        return f"[{len(value)} chars, sha256:{hashlib.sha256(value.encode()).hexdigest()[:12]}]"
    if isinstance(value, dict):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v, key) for v in value]
    if isinstance(value, str):
        if len(value) > settings.limits.audit_arg_max_chars:
            # Long text is a pasted CV or JD: it holds personal data and the log cannot delete rows,
            # so keep only its length and a short fingerprint, never any of its content.
            return f"[{len(value)} chars, sha256:{hashlib.sha256(value.encode()).hexdigest()[:12]}]"
        return PHONE.sub("[PHONE]", EMAIL.sub("[EMAIL]", value))
    return value


def args_hash(args: dict) -> str:
    canonical = json.dumps(args, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class AuditLog:
    def __init__(self, path: str = "app.db"):
        """`path` may be a file or ":memory:". One shared connection, guarded by a lock."""
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)

    def record_decision(
        self,
        *,
        trace_id: str | None,
        user_id: str | None,
        agent_id: str,
        tool: str,
        args: dict,
        decision: str,
        step: str,
        code: str | None = None,
    ) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO audit (ts, trace_id, user_id, agent_id, tool, args_hash, args,"
                " decision, step, code) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    datetime.now(UTC).isoformat(),
                    trace_id,
                    user_id,
                    agent_id,
                    tool,
                    args_hash(args),
                    json.dumps(redact(args), default=str),
                    decision,
                    step,
                    code,
                ),
            )
            return cur.lastrowid

    def record_result(
        self, audit_id: int, status: str, latency_ms: float, cost: float | None = None
    ) -> None:
        """Fill in the outcome of an allowed call. Can be done once per row."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE audit SET result_status = ?, latency_ms = ?, cost = ? WHERE id = ?",
                (status, latency_ms, cost, audit_id),
            )

    def rows(self, **filters: Any) -> list[dict]:
        """Rows matching equality filters on column names, oldest first (tests, attack runner)."""
        allowed = {"agent_id", "tool", "decision", "step", "code", "user_id", "trace_id"}
        bad = set(filters) - allowed
        if bad:
            raise ValueError(f"cannot filter on {sorted(bad)}")
        where = " AND ".join(f"{k} = ?" for k in filters) or "1"
        with self._lock:
            cur = self._conn.execute(
                f"SELECT * FROM audit WHERE {where} ORDER BY id", tuple(filters.values())
            )
            return [dict(r) for r in cur.fetchall()]

    def for_trace(self, user_id: str, trace_id: str, limit: int = 1000) -> tuple[list[dict], bool]:
        """One chat's rows for a user, oldest first. At most `limit` (the newest); the flag says
        whether older rows were left out."""
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM audit WHERE user_id = ? AND trace_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, trace_id, limit + 1),
            )
            found = [dict(r) for r in cur.fetchall()]
        return found[:limit][::-1], len(found) > limit

    def recent(self, user_id: str, limit: int = 100) -> list[dict]:
        """A user's latest rows, newest first, at most `limit` (never more than 500)."""
        limit = max(1, min(int(limit), 500))
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM audit WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit)
            )
            return [dict(r) for r in cur.fetchall()]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
