"""Approvals routes (experiment): SQLite-backed pending list and decisions.

The real version (Sprint 4) adds single-use tokens bound to the payload hash.
"""

import json
import os
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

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
            created_at TEXT NOT NULL, decided_at TEXT)"""
    )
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
    aid = str(uuid.uuid4())
    with _conn() as c:
        c.execute(
            "INSERT INTO approvals (id, action, payload, created_at) VALUES (?, ?, ?, ?)",
            (aid, body.action, json.dumps(body.payload), datetime.now(UTC).isoformat()),
        )
    return {"id": aid, "status": "pending"}


@router.get("")
def list_approvals(status: Literal["pending", "approved", "rejected"] = "pending") -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM approvals WHERE status = ? ORDER BY created_at", (status,)
        ).fetchall()
    return [_row(r) for r in rows]


@router.post("/{approval_id}/decision")
def decide(approval_id: str, body: DecisionIn) -> dict:
    with _conn() as c:
        cur = c.execute(
            "UPDATE approvals SET status = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
            (body.decision, datetime.now(UTC).isoformat(), approval_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "approval not found or already decided")
        row = c.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    return _row(row)
