"""Per-user storage for parsed documents and fit results (plain SQLite, no LLM).

The parse tools save the cleaned text here; `save_fit_result` reads it back to check that every
evidence span really occurs in the document. The model never supplies the text it is checked
against. Everything is keyed by user_id, so one user cannot read another's documents.
"""

import hashlib
import json
import logging
import sqlite3
import threading
import uuid

from src.backend.models.contracts import FitResult, JobSpec

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    user_id TEXT NOT NULL, doc_id TEXT NOT NULL, kind TEXT NOT NULL,
    text TEXT NOT NULL, sha256 TEXT NOT NULL, flags TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (user_id, doc_id)
);
CREATE TABLE IF NOT EXISTS fit_results (
    user_id TEXT NOT NULL, cv_id TEXT NOT NULL, jd_id TEXT NOT NULL, result TEXT NOT NULL,
    PRIMARY KEY (user_id, cv_id, jd_id)
);
CREATE TABLE IF NOT EXISTS reports (
    user_id TEXT NOT NULL, report_id TEXT NOT NULL, cv_id TEXT NOT NULL,
    markdown TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, report_id)
);
CREATE TABLE IF NOT EXISTS uploads (
    user_id TEXT NOT NULL, file_id TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, file_id)
);
CREATE TABLE IF NOT EXISTS jobs (
    user_id TEXT NOT NULL, jd_id TEXT NOT NULL, spec TEXT NOT NULL,
    PRIMARY KEY (user_id, jd_id)
);
CREATE TABLE IF NOT EXISTS drafts (
    user_id TEXT NOT NULL, draft_id TEXT NOT NULL, jd_id TEXT NOT NULL,
    to_addr TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, draft_id)
);
CREATE TABLE IF NOT EXISTS sent_emails (
    user_id TEXT NOT NULL, jd_id TEXT NOT NULL, draft_id TEXT NOT NULL, via TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, jd_id)
);
"""


log = logging.getLogger(__name__)


def pasted_doc_id(kind: str, text: str) -> str:
    return f"{kind}:pasted-{hashlib.sha256(text.encode()).hexdigest()[:12]}"


class WorkStore:
    def __init__(self, path: str):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        self._conn.executescript(_SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Bring a database created by an older version up to date (CREATE IF NOT EXISTS does not)."""
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(documents)")}
        if "flags" not in columns:
            self._conn.execute("ALTER TABLE documents ADD COLUMN flags TEXT NOT NULL DEFAULT '[]'")
            self._conn.commit()

    def put_document(
        self, user_id: str, doc_id: str, kind: str, text: str, flags: list[str] | None = None
    ) -> None:
        digest = hashlib.sha256(text.encode()).hexdigest()
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, doc_id, kind, text, digest, json.dumps(flags or [])),
            )

    def get_document(self, user_id: str, doc_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT text FROM documents WHERE user_id = ? AND doc_id = ?", (user_id, doc_id)
            ).fetchone()
        return row[0] if row else None

    def get_flags(self, user_id: str, doc_id: str) -> list[str]:
        """The parse tool's suspicion flags for a stored document (empty if none or unknown)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT flags FROM documents WHERE user_id = ? AND doc_id = ?", (user_id, doc_id)
            ).fetchone()
        return json.loads(row[0]) if row else []

    def put_fit_result(self, user_id: str, result: FitResult) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO fit_results VALUES (?, ?, ?, ?)",
                (user_id, result.cv_id, result.jd_id, result.model_dump_json()),
            )

    def delete_document(self, user_id: str, doc_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM documents WHERE user_id = ? AND doc_id = ?", (user_id, doc_id)
            )

    def delete_fit_result(self, user_id: str, cv_id: str, jd_id: str) -> None:
        """Clear an old result before a new run, so a failed run cannot pass off the old score."""
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM fit_results WHERE user_id = ? AND cv_id = ? AND jd_id = ?",
                (user_id, cv_id, jd_id),
            )

    def fit_results(
        self, user_id: str, cv_id: str | None = None, jd_id: str | None = None
    ) -> list[FitResult]:
        sql, params = "SELECT result FROM fit_results WHERE user_id = ?", [user_id]
        for column, value in (("cv_id", cv_id), ("jd_id", jd_id)):
            if value:
                sql, params = f"{sql} AND {column} = ?", [*params, value]
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        results = []
        for (raw,) in rows:
            try:
                results.append(FitResult.model_validate_json(raw))
            except (
                ValueError
            ):  # a row saved under an older contract: skip it, do not break the rest
                log.warning("skipping a stored fit result that no longer validates")
        return results

    def put_report(self, user_id: str, report_id: str, cv_id: str, markdown: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO reports (user_id, report_id, cv_id, markdown) "
                "VALUES (?, ?, ?, ?)",
                (user_id, report_id, cv_id, markdown),
            )

    def get_report(self, user_id: str, report_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT markdown FROM reports WHERE user_id = ? AND report_id = ?",
                (user_id, report_id),
            ).fetchone()
        return row[0] if row else None

    # ---- the files a user uploaded (so an agent can only name files that really are theirs) -----

    def put_upload(self, user_id: str, file_id: str, kind: str, name: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO uploads (user_id, file_id, kind, name) VALUES (?, ?, ?, ?)",
                (user_id, file_id, kind, name),
            )

    def get_upload(self, user_id: str, file_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT kind, name FROM uploads WHERE user_id = ? AND file_id = ?",
                (user_id, file_id),
            ).fetchone()
        return {"file_id": file_id, "kind": row[0], "name": row[1]} if row else None

    def list_uploads(self, user_id: str, limit: int = 30) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT file_id, kind, name FROM uploads WHERE user_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [{"file_id": r[0], "kind": r[1], "name": r[2]} for r in rows]

    # ---- the validated job (what the Application agent may see) --------------------------------

    def put_job(self, user_id: str, jd_id: str, spec: JobSpec) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO jobs VALUES (?, ?, ?)",
                (user_id, jd_id, spec.model_dump_json()),
            )

    def delete_job(self, user_id: str, jd_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM jobs WHERE user_id = ? AND jd_id = ?", (user_id, jd_id))

    def get_job(self, user_id: str, jd_id: str) -> JobSpec | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT spec FROM jobs WHERE user_id = ? AND jd_id = ?", (user_id, jd_id)
            ).fetchone()
        return JobSpec.model_validate_json(row[0]) if row else None

    # ---- email drafts (immutable: an edit is a new draft) and the one-send-per-job rule ---------

    def put_draft(self, user_id: str, jd_id: str, to_addr: str, subject: str, body: str) -> str:
        draft_id = uuid.uuid4().hex[:12]
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO drafts (user_id, draft_id, jd_id, to_addr, subject, body) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, draft_id, jd_id, to_addr, subject, body),
            )
        return draft_id

    def get_draft(self, user_id: str, draft_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT jd_id, to_addr, subject, body FROM drafts "
                "WHERE user_id = ? AND draft_id = ?",
                (user_id, draft_id),
            ).fetchone()
        return (
            {"draft_id": draft_id, "jd_id": row[0], "to": row[1], "subject": row[2], "body": row[3]}
            if row
            else None
        )

    def claim_send(self, user_id: str, jd_id: str, draft_id: str, via: str = "pending") -> bool:
        """Reserve the one allowed send for this job. False if it was already sent (or claimed)."""
        try:
            with self._lock, self._conn:
                self._conn.execute(
                    "INSERT INTO sent_emails (user_id, jd_id, draft_id, via) VALUES (?, ?, ?, ?)",
                    (user_id, jd_id, draft_id, via),
                )
        except sqlite3.IntegrityError:
            return False
        return True

    def finish_send(self, user_id: str, jd_id: str, via: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE sent_emails SET via = ? WHERE user_id = ? AND jd_id = ?",
                (via, user_id, jd_id),
            )

    def release_send(self, user_id: str, jd_id: str) -> None:
        """Give the claim back after a failed send, so the user can try again."""
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM sent_emails WHERE user_id = ? AND jd_id = ?", (user_id, jd_id)
            )

    def close(self) -> None:
        self._conn.close()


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
