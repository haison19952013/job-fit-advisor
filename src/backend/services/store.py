"""Per-user storage for parsed documents and fit results (plain SQLite, no LLM).

The parse tools save the cleaned text here; `save_fit_result` reads it back to check that every
evidence span really occurs in the document. The model never supplies the text it is checked
against. Everything is keyed by user_id, so one user cannot read another's documents.
"""

import hashlib
import json
import sqlite3
import threading

from src.backend.models.contracts import FitResult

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
"""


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

    def fit_results(self, user_id: str, cv_id: str | None = None) -> list[FitResult]:
        sql, params = "SELECT result FROM fit_results WHERE user_id = ?", [user_id]
        if cv_id:
            sql, params = sql + " AND cv_id = ?", [*params, cv_id]
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [FitResult.model_validate_json(r[0]) for r in rows]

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
