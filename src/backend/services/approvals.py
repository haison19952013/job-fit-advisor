"""Approval rows (SQLite): what the user was asked to approve, and whether it was used.

One row per tool call that needs approval, keyed by ADK's function_call_id and the user. The row
holds the hash of the exact content (see harness/scopes.py), an expiry and a status:
pending -> used (the call ran), or rejected. The user's yes or no itself travels through ADK's
confirmation; this table is what makes it single-use, time-limited and bound to the content.
The table is defined in services/tables.py; times are ISO-8601 UTC text (the `clock` stays a
function returning epoch seconds, so tests can move time).
"""

import json
import time

import sqlalchemy as sa
from sqlalchemy.dialects.sqlite import insert

from src.backend.services.database import Database, utc_now
from src.backend.services.tables import ApprovalRow

_TABLE = ApprovalRow.__table__


class SqliteApprovalStore:
    def __init__(self, path: str, clock=time.time):
        self._db = Database(path)
        self._clock = clock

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
        row = {
            "id": call_id,
            "user_id": user_id,
            "tool": tool,
            "payload_hash": payload_hash,
            "payload": json.dumps(payload),
            "created_at": utc_now(now),
            "expires_at": utc_now(now + ttl_s),
            "trace_id": trace_id,
        }
        with (
            self._db.write() as session
        ):  # do nothing on a repeat: a retried first call must not reset the row
            session.execute(insert(_TABLE).values(row).on_conflict_do_nothing())

    def get(self, call_id: str, user_id: str) -> dict | None:
        with self._db.read() as session:
            row = (
                session.execute(
                    sa.select(_TABLE).where(_TABLE.c.id == call_id, _TABLE.c.user_id == user_id)
                )
                .mappings()
                .first()
            )
        return self._row(row) if row else None

    def reject(self, call_id: str, user_id: str) -> None:
        with self._db.write() as session:
            session.execute(
                sa.update(_TABLE)
                .where(
                    _TABLE.c.id == call_id,
                    _TABLE.c.user_id == user_id,
                    _TABLE.c.status == "pending",
                )
                .values(status="rejected", decided_at=utc_now(self._clock()))
            )

    def consume(self, call_id: str, user_id: str, payload_hash: str) -> bool:
        """Use the approval up, once: true only if it is pending, unexpired and for this content."""
        now = utc_now(self._clock())
        with self._db.write() as session:
            result = session.execute(
                sa.update(_TABLE)
                .where(
                    _TABLE.c.id == call_id,
                    _TABLE.c.user_id == user_id,
                    _TABLE.c.payload_hash == payload_hash,
                    _TABLE.c.status == "pending",
                    _TABLE.c.expires_at > now,
                )
                .values(status="used", decided_at=now)
            )
            return result.rowcount == 1

    def list_for_user(self, user_id: str, trace_id: str | None = None) -> list[dict]:
        """The user's approvals, newest first; `trace_id` keeps only those asked in one chat."""
        query = sa.select(_TABLE).where(_TABLE.c.user_id == user_id)
        if trace_id is not None:
            query = query.where(_TABLE.c.trace_id == trace_id)
        with self._db.read() as session:
            rows = session.execute(query.order_by(_TABLE.c.created_at.desc())).mappings().all()
        return [self._row(r) for r in rows]

    def _row(self, row) -> dict:
        out = {**row, "payload": json.loads(row["payload"])}
        if out["status"] == "pending" and out["expires_at"] <= utc_now(self._clock()):
            out["status"] = "expired"
        return out

    def close(self) -> None:
        self._db.close()
