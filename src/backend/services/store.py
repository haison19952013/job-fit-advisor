"""Per-user storage for parsed documents and fit results (SQLite through SQLModel, no LLM).

The parse tools save the cleaned text here; `save_fit_result` reads it back to check that every
evidence span really occurs in the document. The model never supplies the text it is checked
against. Everything is keyed by user_id, so one user cannot read another's documents.
The tables are defined in services/tables.py; the connection rules are in services/database.py.

Writes to a row that may already exist are upserts (`ON CONFLICT DO UPDATE`), never SQLite's
replace-on-conflict insert: that deletes the old row first, which would also delete anything that
points at it once tables are linked by foreign keys (tests/test_database.py checks no code uses it).
"""

import hashlib
import json
import logging
import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.sqlite import insert

from src.backend.schemas.contracts import FitResult, JobSpec
from src.backend.services.database import Database, utc_now
from src.backend.services.tables import (
    DocumentRow,
    DraftRow,
    FitResultRow,
    JobRow,
    MemoryRow,
    ReportRow,
)

log = logging.getLogger(__name__)

_ROWID = sa.literal_column("rowid")  # insertion order, to break ties between equal times


def pasted_doc_id(kind: str, text: str) -> str:
    return f"{kind}:pasted-{hashlib.sha256(text.encode()).hexdigest()[:12]}"


def _upsert(session, model, values: dict, keys: tuple[str, ...]) -> None:
    """Insert the row, or update the other columns of the row with the same key."""
    statement = insert(model.__table__).values(values)
    statement = statement.on_conflict_do_update(
        index_elements=list(keys),
        set_={name: statement.excluded[name] for name in values if name not in keys},
    )
    session.execute(statement)


class WorkStore:
    def __init__(self, path: str):
        self._db = Database(path)

    # ---- documents: what the user gave us (an upload, a sample, pasted text) and what a parse read ----

    def put_upload(
        self, user_id: str, file_id: str, kind: str, name: str, chat_id: str = ""
    ) -> None:
        """Register an attached file, so an agent can only name files that really are the user's.
        Its text stays empty until a parse tool reads it."""
        values = {
            "user_id": user_id,
            "id": f"{kind}:{file_id}",
            "kind": kind,
            "source": "upload",
            "file_id": file_id,
            "name": name,
            "chat_id": chat_id or None,
        }
        statement = insert(DocumentRow.__table__).values(values)
        statement = statement.on_conflict_do_update(
            index_elements=["user_id", "id"],
            set_={column: statement.excluded[column] for column in ("source", "name", "chat_id")},
        )
        with self._db.write() as session:
            session.execute(statement)

    @staticmethod
    def _new_document(user_id: str, doc_id: str, kind: str) -> dict:
        """The columns of a document nobody uploaded: a bundled sample or pasted text."""
        pasted = doc_id.startswith(f"{kind}:pasted-")
        return {
            "user_id": user_id,
            "id": doc_id,
            "kind": kind,
            "source": "pasted" if pasted else "sample",
            "file_id": None if pasted else doc_id.split(":", 1)[1],
        }

    def ensure_document(self, user_id: str, doc_id: str) -> None:
        """Make sure the document row exists (empty text), so a job or a score can point at it."""
        values = self._new_document(user_id, doc_id, doc_id.split(":", 1)[0])
        with self._db.write() as session:
            session.execute(insert(DocumentRow.__table__).values(values).on_conflict_do_nothing())

    def put_document(
        self, user_id: str, doc_id: str, kind: str, text: str, flags: list[str] | None = None
    ) -> None:
        """Store what a parse tool read. An uploaded file keeps its name and chat."""
        values = {
            **self._new_document(user_id, doc_id, kind),
            "text": text,
            "flags": json.dumps(flags or []),
        }
        statement = insert(DocumentRow.__table__).values(values)
        statement = statement.on_conflict_do_update(
            index_elements=["user_id", "id"],
            set_={"text": statement.excluded.text, "flags": statement.excluded.flags},
        )
        with self._db.write() as session:
            session.execute(statement)

    def _document(self, session, user_id: str, doc_id: str) -> DocumentRow | None:
        return session.get(DocumentRow, (user_id, doc_id))

    def get_document(self, user_id: str, doc_id: str) -> str | None:
        """The cleaned text, or None if the document is unknown or has not been read in this run."""
        with self._db.read() as session:
            row = self._document(session, user_id, doc_id)
            return row.text if row else None

    def get_flags(self, user_id: str, doc_id: str) -> list[str]:
        """The parse tool's suspicion flags for a stored document (empty if none or unknown)."""
        with self._db.read() as session:
            row = self._document(session, user_id, doc_id)
            return json.loads(row.flags) if row else []

    def clear_reading(self, user_id: str, cv_id: str, jd_id: str) -> None:
        """Start a scoring run clean: forget the job's text, its flags, its reading and the old
        score of this CV against it, so a failed run can never pass off an earlier run's rows."""
        with self._db.write() as session:
            session.execute(
                sa.update(DocumentRow)
                .where(DocumentRow.user_id == user_id, DocumentRow.id == jd_id)
                .values(text=None, flags="[]")
            )
            session.execute(
                sa.delete(JobRow).where(JobRow.user_id == user_id, JobRow.jd_id == jd_id)
            )
            session.execute(
                sa.delete(FitResultRow).where(
                    FitResultRow.user_id == user_id,
                    FitResultRow.cv_id == cv_id,
                    FitResultRow.jd_id == jd_id,
                )
            )

    def delete_document(self, user_id: str, doc_id: str) -> None:
        """Remove a document with everything that points at it (its job and its scores)."""
        with self._db.write() as session:
            session.execute(
                sa.delete(DocumentRow).where(
                    DocumentRow.user_id == user_id, DocumentRow.id == doc_id
                )
            )

    def _uploads(self, user_id: str, chat_id: str | None):
        query = sa.select(DocumentRow.file_id, DocumentRow.kind, DocumentRow.name).where(
            DocumentRow.user_id == user_id, DocumentRow.source == "upload"
        )
        return query.where(DocumentRow.chat_id == chat_id) if chat_id is not None else query

    def get_upload(self, user_id: str, file_id: str, chat_id: str | None = None) -> dict | None:
        """A user's upload; with `chat_id`, only if it was attached in that chat."""
        query = self._uploads(user_id, chat_id).where(DocumentRow.file_id == file_id)
        with self._db.read() as session:
            row = session.execute(query).first()
        return {"file_id": file_id, "kind": row[1], "name": row[2]} if row else None

    def list_uploads(self, user_id: str, chat_id: str | None = None, limit: int = 30) -> list[dict]:
        query = self._uploads(user_id, chat_id).order_by(_ROWID.desc()).limit(limit)
        with self._db.read() as session:
            rows = session.execute(query).all()
        return [{"file_id": r[0], "kind": r[1], "name": r[2]} for r in rows]

    # ---- scores and reports -----------------------------------------------------------------

    def put_fit_result(self, user_id: str, result: FitResult) -> None:
        """Both documents must exist (the database refuses a score that points at nothing)."""
        values = {
            "user_id": user_id,
            "cv_id": result.cv_id,
            "jd_id": result.jd_id,
            "result": result.model_dump_json(),
        }
        with self._db.write() as session:
            _upsert(session, FitResultRow, values, ("user_id", "cv_id", "jd_id"))

    def delete_fit_result(self, user_id: str, cv_id: str, jd_id: str) -> None:
        """Clear an old result before a new run, so a failed run cannot pass off the old score."""
        with self._db.write() as session:
            session.execute(
                sa.delete(FitResultRow).where(
                    FitResultRow.user_id == user_id,
                    FitResultRow.cv_id == cv_id,
                    FitResultRow.jd_id == jd_id,
                )
            )

    def fit_results(
        self, user_id: str, cv_id: str | None = None, jd_id: str | None = None
    ) -> list[FitResult]:
        query = sa.select(FitResultRow.result).where(FitResultRow.user_id == user_id)
        if cv_id:
            query = query.where(FitResultRow.cv_id == cv_id)
        if jd_id:
            query = query.where(FitResultRow.jd_id == jd_id)
        with self._db.read() as session:
            rows = session.execute(query).scalars().all()
        results = []
        for raw in rows:
            try:
                results.append(FitResult.model_validate_json(raw))
            except (
                ValueError
            ):  # a row saved under an older contract: skip it, do not break the rest
                log.warning("skipping a stored fit result that no longer validates")
        return results

    def put_report(self, user_id: str, report_id: str, markdown: str) -> None:
        values = {"user_id": user_id, "report_id": report_id, "markdown": markdown}
        with self._db.write() as session:
            _upsert(session, ReportRow, values, ("user_id", "report_id"))

    def get_report(self, user_id: str, report_id: str) -> str | None:
        with self._db.read() as session:
            row = session.get(ReportRow, (user_id, report_id))
            return row.markdown if row else None

    # ---- memory (written only by services/memory.py: numbers, a hash and a file name) ----------

    def put_memory(self, user_id: str, jd_hash: str, label: str, overall: int, bucket: str) -> None:
        now = utc_now()
        statement = insert(MemoryRow.__table__).values(
            user_id=user_id,
            jd_hash=jd_hash,
            label=label,
            overall=overall,
            bucket=bucket,
            times=1,
            last_scored=now,
        )
        statement = statement.on_conflict_do_update(
            index_elements=["user_id", "jd_hash"],
            set_={
                "label": statement.excluded.label,
                "overall": statement.excluded.overall,
                "bucket": statement.excluded.bucket,
                "times": MemoryRow.__table__.c.times + 1,  # the same posting scored again
                "last_scored": now,
            },
        )
        with self._db.write() as session:
            session.execute(statement)

    def get_memory(self, user_id: str, limit: int = 30) -> list[dict]:
        query = (
            sa.select(
                MemoryRow.label,
                MemoryRow.overall,
                MemoryRow.bucket,
                MemoryRow.times,
                MemoryRow.last_scored,
            )
            .where(MemoryRow.user_id == user_id)
            .order_by(MemoryRow.last_scored.desc(), _ROWID.desc())
            .limit(limit)
        )
        with self._db.read() as session:
            rows = session.execute(query).all()
        keys = ("job", "overall", "bucket", "times_scored", "last_scored")
        return [dict(zip(keys, r, strict=True)) for r in rows]

    # ---- the validated job (what the Application agent may see) --------------------------------

    def put_job(self, user_id: str, jd_id: str, spec: JobSpec) -> None:
        values = {"user_id": user_id, "jd_id": jd_id, "spec": spec.model_dump_json()}
        with self._db.write() as session:
            _upsert(session, JobRow, values, ("user_id", "jd_id"))

    def delete_job(self, user_id: str, jd_id: str) -> None:
        with self._db.write() as session:
            session.execute(
                sa.delete(JobRow).where(JobRow.user_id == user_id, JobRow.jd_id == jd_id)
            )

    def get_job(self, user_id: str, jd_id: str) -> JobSpec | None:
        with self._db.read() as session:
            row = session.get(JobRow, (user_id, jd_id))
            return JobSpec.model_validate_json(row.spec) if row else None

    # ---- email drafts (immutable: an edit is a new draft) and the one-send-per-job rule ---------

    def put_draft(self, user_id: str, jd_id: str, to_addr: str, subject: str, body: str) -> str:
        draft_id = uuid.uuid4().hex[:12]
        with self._db.write() as session:
            session.add(
                DraftRow(
                    user_id=user_id,
                    draft_id=draft_id,
                    jd_id=jd_id,
                    to_addr=to_addr,
                    subject=subject,
                    body=body,
                )
            )
        return draft_id

    def get_draft(self, user_id: str, draft_id: str) -> dict | None:
        with self._db.read() as session:
            row = session.get(DraftRow, (user_id, draft_id))
            if row is None:
                return None
            return {
                "draft_id": draft_id,
                "jd_id": row.jd_id,
                "to": row.to_addr,
                "subject": row.subject,
                "body": row.body,
            }

    def claim_send(self, user_id: str, jd_id: str, draft_id: str, via: str = "pending") -> bool:
        """Reserve the one allowed send for this job, on this draft. False if the job was already
        sent (or claimed) by any draft, or if this draft does not exist or is not for this job."""
        try:
            with self._db.write() as session:
                claimed = session.execute(
                    sa.update(DraftRow)
                    .where(
                        DraftRow.user_id == user_id,
                        DraftRow.draft_id == draft_id,
                        DraftRow.jd_id == jd_id,
                        DraftRow.send_claimed_at.is_(None),
                    )
                    .values(send_claimed_at=utc_now(), sent_via=via)
                )
                return claimed.rowcount == 1
        except sa.exc.IntegrityError:  # another draft of this job holds the claim
            return False

    def finish_send(self, user_id: str, jd_id: str, via: str) -> None:
        with self._db.write() as session:
            session.execute(
                sa.update(DraftRow)
                .where(
                    DraftRow.user_id == user_id,
                    DraftRow.jd_id == jd_id,
                    DraftRow.send_claimed_at.is_not(None),
                )
                .values(sent_via=via)
            )

    def release_send(self, user_id: str, jd_id: str) -> None:
        """Give the claim back after a failed send, so the user can try again."""
        with self._db.write() as session:
            session.execute(
                sa.update(DraftRow)
                .where(
                    DraftRow.user_id == user_id,
                    DraftRow.jd_id == jd_id,
                    DraftRow.send_claimed_at.is_not(None),
                )
                .values(send_claimed_at=None, sent_via=None)
            )

    def close(self) -> None:
        self._db.close()


_store: WorkStore | None = None


def get_store() -> WorkStore:
    """The process-wide store (the app database). Evals and tests swap it with `set_store`."""
    global _store
    if _store is None:
        from src.config import settings

        _store = WorkStore(settings.app_db)
    return _store


def set_store(store: WorkStore | None) -> None:
    global _store
    _store = store
