"""The database module: one set of rules for app.db, a version number, and a refusal (never a
deletion) when the file was made by another layout."""

import re
import sqlite3
import threading
from pathlib import Path

import pytest

from src.backend.harness.audit import AuditLog
from src.backend.services.approvals import SqliteApprovalStore
from src.backend.services.database import (
    SCHEMA_VERSION,
    Database,
    SchemaMismatch,
    check_file,
    utc_now,
)
from src.backend.services.store import WorkStore


def old_layout(path: Path) -> bytes:
    """A database as an older version of the app left it: tables, but no layout version."""
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE documents (user_id TEXT, doc_id TEXT, text TEXT)")
    con.execute("INSERT INTO documents VALUES ('u', 'cv:a', 'old text')")
    con.commit()
    con.close()
    return path.read_bytes()


def test_a_new_file_gets_every_table_the_version_and_the_rules(tmp_path):
    db = Database(str(tmp_path / "app.db"))
    assert db.raw("PRAGMA user_version") == [(SCHEMA_VERSION,)]
    assert db.raw("PRAGMA journal_mode") == [("wal",)]
    names = {r[0] for r in db.raw("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"documents", "fit_results", "reports", "memory_history", "jobs"} <= names
    assert {"drafts", "tool_approvals", "audit"} <= names
    assert "sent_emails" not in names  # the claim on a send is a column of drafts
    assert "approvals" not in names  # the old, unused table is gone
    assert "uploads" not in names  # an upload is a row of documents
    with db.engine.connect() as con:  # the rule is set on every connection the pool opens
        assert con.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    db.close()


def test_every_table_is_strict(tmp_path):
    db = Database(str(tmp_path / "app.db"))
    for name, sql in db.raw("SELECT name, sql FROM sqlite_master WHERE type = 'table'"):
        if not name.startswith("sqlite_"):
            assert "STRICT" in sql, name
    with pytest.raises(sqlite3.DatabaseError, match="datatype"):
        db.raw(
            "INSERT INTO audit (id, ts, agent_id, tool, args_hash, args, decision, step) "
            "VALUES ('not a number', 't', 'a', 't', 'h', '{}', 'allow', 'passed')"
        )
    db.close()


def test_an_old_file_is_refused_and_left_exactly_as_it_was(tmp_path):
    path = tmp_path / "old.db"
    before = old_layout(path)
    for opener in (WorkStore, AuditLog, SqliteApprovalStore, Database):
        with pytest.raises(SchemaMismatch, match="Move or delete"):
            opener(str(path))
    assert path.read_bytes() == before
    assert not (tmp_path / "old.db-wal").exists() and not (tmp_path / "old.db-shm").exists()


def test_the_refusal_names_the_file_and_the_extra_files_to_move(tmp_path):
    path = tmp_path / "old.db"
    old_layout(path)
    message = check_file(str(path))
    assert str(path) in message and "-wal" in message and "-shm" in message


def test_a_file_with_another_version_is_refused(tmp_path):
    db = Database(str(tmp_path / "app.db"))
    db.raw(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    db.close()
    assert "layout" in check_file(str(tmp_path / "app.db"))
    with pytest.raises(SchemaMismatch):
        WorkStore(str(tmp_path / "app.db"))


def test_a_file_made_by_this_layout_opens_again_and_keeps_its_rows(tmp_path):
    path = str(tmp_path / "app.db")
    first = WorkStore(path)
    first.put_document("u", "cv:a", "cv", "kept text")
    first.close()
    again = WorkStore(path)
    assert again.get_document("u", "cv:a") == "kept text"
    again.close()


def test_checking_a_missing_file_does_not_create_it(tmp_path):
    path = tmp_path / "nothing.db"
    assert check_file(str(path)) is None
    assert not path.exists()
    path.write_bytes(b"")  # an empty file is a new database
    assert check_file(str(path)) is None


def test_memory_gives_every_store_its_own_private_database():
    one, other = WorkStore(":memory:"), WorkStore(":memory:")
    one.put_document("u", "cv:a", "cv", "only in one")
    assert other.get_document("u", "cv:a") is None
    one.close()
    other.close()


def test_times_have_one_fixed_width_so_text_order_is_time_order():
    assert len(utc_now(0.0)) == len(utc_now(0.5)) == len(utc_now())
    assert utc_now(1.0) < utc_now(2.0) < utc_now(1_000_000.0)


def test_three_stores_on_one_file_under_eight_threads_lose_nothing(tmp_path):
    path = str(tmp_path / "app.db")
    audit, approvals, work = AuditLog(path), SqliteApprovalStore(path), WorkStore(path)
    errors = []

    def worker(k):
        try:
            for i in range(20):
                audit.record_decision(
                    trace_id=f"t{k}",
                    user_id="u",
                    agent_id="a",
                    tool="x",
                    args={"i": i},
                    decision="allow",
                    step="passed",
                )
                approvals.create(f"c{k}-{i}", "u", "send", "h", {}, 900)
                work.put_document("u", f"cv:{k}-{i}", "cv", "text")
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    assert len(audit.rows()) == 160
    assert len(approvals.list_for_user("u")) == 160
    assert len(work._db.raw("SELECT * FROM documents")) == 160
    for store in (audit, approvals, work):
        store.close()


def test_an_approval_is_used_exactly_once_when_eight_threads_race_for_it(tmp_path):
    approvals = SqliteApprovalStore(str(tmp_path / "app.db"))
    approvals.create("call", "u", "send", "hash", {}, 900)
    wins = []

    def consume():
        wins.append(approvals.consume("call", "u", "hash"))

    threads = [threading.Thread(target=consume) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(wins) == [False] * 7 + [True]
    approvals.close()


def test_no_code_replaces_a_row_by_deleting_it_first():
    """`INSERT OR REPLACE` deletes the old row, which would also delete whatever points at it once
    tables are linked by foreign keys; every write that may hit an existing row is an upsert."""
    replace_insert = re.compile(r"INSERT\s+OR\s+REPLACE", re.IGNORECASE)
    offenders = [
        str(p)
        for p in Path("src/backend").rglob("*.py")
        if replace_insert.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []
