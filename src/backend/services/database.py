"""The one place that opens app.db: its rules, its version, its tables.

Every store (work store, audit log, approvals) gets its database from `Database(path)`, so the rules
are written once: foreign keys on, write-ahead log, a wait when the file is busy, and a version number
stored in the file. The tables themselves are in `tables.py`.

Opening a file made by another layout stops with `SchemaMismatch` and changes nothing: the owner
decides whether to move or delete it. Nothing here ever deletes a database file the user made.

`":memory:"` (tests and evals) gets its own private temporary file instead, because one in-memory
connection shared by threads is not safe (measured: writes were lost), and a file is.
"""

import os
import shutil
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import create_engine, event
from sqlmodel import Session, SQLModel

SCHEMA_VERSION = 2  # 2: uploads merged into documents, foreign keys along the document chain
BUSY_WAIT_MS = 5000


class SchemaMismatch(RuntimeError):
    """The database file was made by a different layout of the tables."""


def utc_now(epoch: float | None = None) -> str:
    """Time as ISO-8601 UTC text with a fixed width, so that sorting it as text is correct."""
    moment = datetime.fromtimestamp(epoch, UTC) if epoch is not None else datetime.now(UTC)
    return moment.isoformat(timespec="microseconds")


def _read_only(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)


def check_file(path: str) -> str | None:
    """None if `path` can be used as app.db (new, empty, or made by this layout), else the reason.
    Reads only: never creates the file and never changes it."""
    if path == ":memory:":
        return None
    folder = os.path.dirname(os.path.abspath(path))
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return None if os.access(folder, os.W_OK) else f"cannot write in {folder}"
    try:
        con = _read_only(path)
        try:
            version = con.execute("PRAGMA user_version").fetchone()[0]
            tables = con.execute(
                "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error as e:
        return f"cannot read {path}: {e}"
    if version == SCHEMA_VERSION or (version == 0 and tables == 0):
        return None
    return (
        f"{path} was made by another version of the app (layout {version}, this app needs "
        f"{SCHEMA_VERSION}). Nothing was changed. Move or delete {path} (and {path}-wal, "
        f"{path}-shm if they exist), then start again."
    )


class Database:
    """One open app.db. `read()` and `write()` give a Session for one call; a store keeps one of these."""

    def __init__(self, path: str):
        self._tmp = None
        if path == ":memory:":
            self._tmp = tempfile.mkdtemp(prefix="jobfit-db-")
            path = os.path.join(self._tmp, "private.db")
        else:
            problem = check_file(path)  # before the file is touched
            if problem:
                raise SchemaMismatch(problem)
        self.path = path
        self.engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})

        @event.listens_for(self.engine, "connect")
        def _rules(dbapi, _record):
            dbapi.isolation_level = None  # we send BEGIN ourselves, only for writes
            cur = dbapi.cursor()
            cur.execute("PRAGMA foreign_keys = ON")
            cur.execute(f"PRAGMA busy_timeout = {BUSY_WAIT_MS}")
            cur.execute("PRAGMA journal_mode = WAL")
            cur.close()

        self._create_tables()

    def _create_tables(self) -> None:
        """A new file gets the tables and the version in one transaction; a file with the right
        version is left as it is. Two stores opening the same new file at once cannot both create."""
        from src.backend.services import tables  # noqa: F401  (registers the tables on the metadata)

        with self.engine.connect() as con:
            con.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                version = con.exec_driver_sql("PRAGMA user_version").scalar()
                count = con.exec_driver_sql(
                    "SELECT count(*) FROM sqlite_master "
                    "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                ).scalar()
                if version == 0 and count == 0:
                    SQLModel.metadata.create_all(con)
                    con.exec_driver_sql(f"PRAGMA user_version = {SCHEMA_VERSION}")
                elif version != SCHEMA_VERSION:
                    raise SchemaMismatch(check_file(self.path) or f"layout {version} not supported")
            except BaseException:
                con.rollback()
                raise
            con.commit()

    def read(self) -> Session:
        """A Session for reading. Nothing is locked: under WAL a reader never blocks a writer."""
        return Session(self.engine)

    @contextmanager
    def write(self):
        """A Session for one write call: takes the write lock first (waits up to BUSY_WAIT_MS),
        commits when the block ends, and rolls back if it raises."""
        with Session(self.engine) as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            yield session
            session.commit()

    def raw(self, sql: str, params: tuple = ()) -> list[tuple]:
        """Plain SQL on the real connection (tests: tamper with a row, prove a trigger fires)."""
        con = self.engine.raw_connection()
        try:
            return con.execute(sql, params).fetchall()
        finally:
            con.close()

    def close(self) -> None:
        self.engine.dispose()
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
