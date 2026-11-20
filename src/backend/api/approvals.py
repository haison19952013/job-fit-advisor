"""Approvals routes (experiment): SQLite-backed pending list and decisions, per user.

Every row belongs to the user whose key made the request; another user's approval is invisible
(404), so nobody can read or decide someone else's. The real version (Sprint 4) is created only by
the harness, never by a client, and is bound to the payload hash.
"""

import json
import os
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from src.backend.api.files import current_user

router = APIRouter(prefix="/approvals", tags=["approvals"])


def _db_path() -> str:
    return os.environ.get("APP_DB", "app.db")


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS approvals (
            id TEXT PRIMARY KEY, action TEXT NOT NULL, payload TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL, decided_at TEXT, user_id TEXT NOT NULL DEFAULT '')"""
    )
    if "user_id" not in {r[1] for r in conn.execute("PRAGMA table_info(approvals)")}:
        conn.execute("ALTER TABLE approvals ADD COLUMN user_id TEXT NOT NULL DEFAULT ''")
    return conn


class ApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(max_length=64)
    payload: dict


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]


def _row(r: sqlite3.Row) -> dict:
    return {**dict(r), "payload": json.loads(r["payload"])}


@router.post("", status_code=201)
def create_approval(body: ApprovalIn) -> dict:
    user_id, aid = current_user(), str(uuid.uuid4())
    with _conn() as c:
        c.execute(
            "INSERT INTO approvals (id, action, payload, created_at, user_id) VALUES (?, ?, ?, ?, ?)",
            (aid, body.action, json.dumps(body.payload), datetime.now(UTC).isoformat(), user_id),
        )
    return {"id": aid, "status": "pending"}


@router.get("")
def list_approvals(status: Literal["pending", "approved", "rejected"] = "pending") -> list[dict]:
    user_id = current_user()
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM approvals WHERE status = ? AND user_id = ? ORDER BY created_at",
            (status, user_id),
        ).fetchall()
    return [_row(r) for r in rows]


@router.post("/{approval_id}/decision")
def decide(approval_id: str, body: DecisionIn) -> dict:
    user_id = current_user()
    with _conn() as c:
        cur = c.execute(
            "UPDATE approvals SET status = ?, decided_at = ? "
            "WHERE id = ? AND user_id = ? AND status = 'pending'",
            (body.decision, datetime.now(UTC).isoformat(), approval_id, user_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "approval not found or already decided")
        row = c.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    return _row(row)
