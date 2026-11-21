"""Approval rows (SQLite): what the user was asked to approve, and whether it was used.

One row per tool call that needs approval, keyed by ADK's function_call_id and the user. The row
holds the hash of the exact content (see harness/scopes.py), an expiry and a status:
pending -> used (the call ran), or rejected. The user's yes or no itself travels through ADK's
confirmation; this table is what makes it single-use, time-limited and bound to the content.
"""

import json
import sqlite3
import threading
import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tool_approvals (
    id TEXT NOT NULL, user_id TEXT NOT NULL, tool TEXT NOT NULL,
    payload_hash TEXT NOT NULL, payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL, expires_at REAL NOT NULL, decided_at REAL,
    trace_id TEXT,
    PRIMARY KEY (id, user_id)
);
"""


class SqliteApprovalStore:
    def __init__(self, path: str, clock=time.time):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._clock = clock
        with self._lock, self._conn:
            self._conn.executescript(_SCHEMA)
            columns = {r["name"] for r in self._conn.execute("PRAGMA table_info(tool_approvals)")}
            if "trace_id" not in columns:  # a database made before approvals knew their chat
                self._conn.execute("ALTER TABLE tool_approvals ADD COLUMN trace_id TEXT")

    def create(
        self,
        call_id: str,
        user_id: str,
        tool: str,
        payload_hash: str,
        payload: dict,
        ttl_s: int,
        trace_id: str | None = None,
    ) -> None:
        now = self._clock()
        with self._lock, self._conn:  # OR IGNORE: a retried first call must not reset the row
            self._conn.execute(
                "INSERT OR IGNORE INTO tool_approvals "
                "(id, user_id, tool, payload_hash, payload, created_at, expires_at, trace_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    call_id,
                    user_id,
                    tool,
                    payload_hash,
                    json.dumps(payload),
                    now,
                    now + ttl_s,
                    trace_id,
                ),
            )

    def get(self, call_id: str, user_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tool_approvals WHERE id = ? AND user_id = ?", (call_id, user_id)
            ).fetchone()
        return self._row(row) if row else None

    def reject(self, call_id: str, user_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE tool_approvals SET status = 'rejected', decided_at = ? "
                "WHERE id = ? AND user_id = ? AND status = 'pending'",
                (self._clock(), call_id, user_id),
            )

    def consume(self, call_id: str, user_id: str, payload_hash: str) -> bool:
        now = self._clock()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE tool_approvals SET status = 'used', decided_at = ? "
                "WHERE id = ? AND user_id = ? AND payload_hash = ? AND status = 'pending' "
                "AND expires_at > ?",
                (now, call_id, user_id, payload_hash, now),
            )
        return cur.rowcount == 1

    def list_for_user(self, user_id: str, trace_id: str | None = None) -> list[dict]:
        """The user's approvals, newest first; `trace_id` keeps only those asked in one chat."""
        sql, args = "SELECT * FROM tool_approvals WHERE user_id = ?", [user_id]
        if trace_id is not None:
            sql, args = sql + " AND trace_id = ?", [*args, trace_id]
        with self._lock:
            rows = self._conn.execute(sql + " ORDER BY created_at DESC", args).fetchall()
        return [self._row(r) for r in rows]

    def _row(self, row: sqlite3.Row) -> dict:
        out = {**dict(row), "payload": json.loads(row["payload"])}
        if out["status"] == "pending" and out["expires_at"] <= self._clock():
            out["status"] = "expired"
        return out

    def close(self) -> None:
        self._conn.close()
