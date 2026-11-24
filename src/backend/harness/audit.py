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
from typing import Any

import sqlalchemy as sa

from src.backend.services.database import Database, utc_now
from src.backend.services.tables import AuditRow
from src.config import settings

SENSITIVE_KEY = re.compile(
    r"pass(word)?|secret|token|api[_-]?key|authorization|credential|ssn|card", re.IGNORECASE
)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
PHONE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
PERSONAL_KEYS = frozenset({"note", "quote"})  # arguments of the memory tools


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
        """`path` may be a file or ":memory:" (a private temporary file). The table and its
        append-only triggers are defined in services/tables.py."""
        self._db = Database(path)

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
        row = AuditRow(
            ts=utc_now(),
            trace_id=trace_id,
            user_id=user_id,
            agent_id=agent_id,
            tool=tool,
            args_hash=args_hash(args),
            args=json.dumps(redact(args), default=str),
            decision=decision,
            step=step,
            code=code,
        )
        with self._db.write() as session:
            session.add(row)
            session.flush()
            return row.id

    def record_result(
        self, audit_id: int, status: str, latency_ms: float, cost: float | None = None
    ) -> None:
        """Fill in the outcome of an allowed call. Can be done once per row."""
        with self._db.write() as session:
            session.execute(
                sa.update(AuditRow)
                .where(AuditRow.id == audit_id)
                .values(result_status=status, latency_ms=latency_ms, cost=cost)
            )

    def _select(self, *conditions, order=None, limit: int | None = None) -> list[dict]:
        query = sa.select(AuditRow.__table__).where(*conditions)
        if order is not None:
            query = query.order_by(order)
        if limit is not None:
            query = query.limit(limit)
        with self._db.read() as session:
            return [dict(r) for r in session.execute(query).mappings().all()]

    def rows(self, **filters: Any) -> list[dict]:
        """Rows matching equality filters on column names, oldest first (tests, attack runner)."""
        allowed = {"agent_id", "tool", "decision", "step", "code", "user_id", "trace_id"}
        bad = set(filters) - allowed
        if bad:
            raise ValueError(f"cannot filter on {sorted(bad)}")
        conditions = [AuditRow.__table__.c[k] == v for k, v in filters.items()]
        return self._select(*conditions, order=AuditRow.id)

    def for_trace(self, user_id: str, trace_id: str, limit: int = 1000) -> tuple[list[dict], bool]:
        """One chat's rows for a user, oldest first. At most `limit` (the newest); the flag says
        whether older rows were left out."""
        found = self._select(
            AuditRow.user_id == user_id,
            AuditRow.trace_id == trace_id,
            order=AuditRow.id.desc(),
            limit=limit + 1,
        )
        return found[:limit][::-1], len(found) > limit

    def recent(self, user_id: str, limit: int = 100) -> list[dict]:
        """A user's latest rows, newest first, at most `limit` (never more than 500)."""
        limit = max(1, min(int(limit), 500))
        return self._select(AuditRow.user_id == user_id, order=AuditRow.id.desc(), limit=limit)

    def close(self) -> None:
        self._db.close()
