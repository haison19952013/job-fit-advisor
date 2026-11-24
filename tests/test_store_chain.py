"""The document chain in app.db: a document, the job read from it, the scores that point at it.
The database itself refuses a link to nothing, and one user's rows can never point at another's."""

import inspect
import sqlite3

import pytest
import sqlalchemy.exc

from src.backend.schemas.contracts import FitResult, JobSpec, ScoreSet
from src.backend.services.store import WorkStore

CV, CV2, JD, JD2 = "cv:a.txt", "cv:b.txt", "jd:x.txt", "jd:y.txt"


@pytest.fixture
def store():
    s = WorkStore(":memory:")
    yield s
    s.close()


def result(cv=CV, jd=JD, overall=70):
    return FitResult(
        cv_id=cv,
        jd_id=jd,
        bucket="strong_fit",
        overall=overall,
        scores=ScoreSet(skills=overall, experience=overall, education=None),
        matched=[],
        gaps=[],
        flags=[],
    )


def seed(store, user="alice"):
    """Two CVs and two jobs, every pair scored, every job read."""
    for cv in (CV, CV2):
        store.put_document(user, cv, "cv", f"text of {cv}")
    for jd in (JD, JD2):
        store.put_document(user, jd, "jd", f"text of {jd}", ["flag"])
        store.put_job(user, jd, JobSpec(title=jd))
    for cv in (CV, CV2):
        for jd in (JD, JD2):
            store.put_fit_result(user, result(cv, jd))


# ---- the database refuses a link to nothing ----------------------------------------------------


def test_a_score_must_point_at_two_documents_that_exist(store):
    store.put_document("alice", CV, "cv", "cv text")
    with pytest.raises(sqlalchemy.exc.IntegrityError, match="FOREIGN KEY"):
        store.put_fit_result("alice", result(CV, JD))  # the job's document is missing


def test_a_job_must_point_at_its_document(store):
    with pytest.raises(sqlalchemy.exc.IntegrityError, match="FOREIGN KEY"):
        store.put_job("alice", JD, JobSpec())


def test_a_score_cannot_point_at_another_users_document(store):
    store.put_document("alice", CV, "cv", "alice's cv")
    store.put_document("bob", JD, "jd", "bob's job")
    with pytest.raises(sqlalchemy.exc.IntegrityError, match="FOREIGN KEY"):
        store.put_fit_result("alice", result(CV, JD))


def test_the_kind_must_match_the_id(store):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        store._db.raw(
            "INSERT INTO documents (user_id, id, kind, source, flags) "
            "VALUES ('u', 'jd:x', 'cv', 'sample', '[]')"
        )


def test_deleting_a_document_removes_its_job_and_its_scores_and_nothing_else(store):
    seed(store)
    store.delete_document("alice", JD)
    assert store.get_job("alice", JD) is None and store.get_job("alice", JD2) is not None
    assert {r.jd_id for r in store.fit_results("alice")} == {JD2}


# ---- starting a scoring run clean --------------------------------------------------------------


def test_clearing_a_reading_empties_the_job_and_this_pairs_score_only(store):
    seed(store)
    store.clear_reading("alice", CV, JD)
    assert store.get_document("alice", JD) is None and store.get_flags("alice", JD) == []
    assert store.get_job("alice", JD) is None
    pairs = {(r.cv_id, r.jd_id) for r in store.fit_results("alice")}
    assert pairs == {(CV, JD2), (CV2, JD), (CV2, JD2)}  # the other CV's score of this job stays
    assert store.get_document("alice", CV) == f"text of {CV}"  # the CV is untouched
    assert store.get_job("alice", JD2) is not None


def test_a_cleared_document_can_be_read_again(store):
    seed(store)
    store.clear_reading("alice", CV, JD)
    store.put_document("alice", JD, "jd", "new text", [])
    assert store.get_document("alice", JD) == "new text"


def test_reading_the_cv_again_does_not_wipe_the_other_scores(store):
    """A write that replaced a row by deleting it first would cascade into every score of this
    CV. Writing the same document again must keep what points at it."""
    seed(store)
    store.put_document("alice", CV, "cv", "the cv, parsed again")
    assert len(store.fit_results("alice")) == 4


# ---- uploads are documents ----------------------------------------------------------------------


def test_an_upload_is_listed_before_it_is_read_and_keeps_its_name_after(store):
    store.put_upload("alice", "f1.txt", "cv", "my cv.txt", "c" * 32)
    assert store.get_document("alice", "cv:f1.txt") is None  # attached, not read yet
    assert store.get_upload("alice", "f1.txt", "c" * 32) == {
        "file_id": "f1.txt",
        "kind": "cv",
        "name": "my cv.txt",
    }
    store.put_document("alice", "cv:f1.txt", "cv", "cleaned text")
    assert store.get_document("alice", "cv:f1.txt") == "cleaned text"
    assert store.get_upload("alice", "f1.txt", "c" * 32)["name"] == "my cv.txt"
    assert store.get_upload("alice", "f1.txt", "d" * 32) is None  # another chat does not see it


def test_samples_and_pasted_text_are_not_listed_as_uploads(store):
    store.put_document("alice", "cv:sample.txt", "cv", "a bundled sample")
    store.put_document("alice", "jd:pasted-0123456789ab", "jd", "pasted text")
    store.put_upload("alice", "mine.txt", "jd", "mine.txt")
    assert [u["file_id"] for u in store.list_uploads("alice")] == ["mine.txt"]
    assert store.get_upload("alice", "sample.txt") is None


def test_uploads_come_newest_first_and_can_be_limited(store):
    for i in range(3):
        store.put_upload("alice", f"f{i}.txt", "jd", f"job {i}", "c" * 32)
    assert [u["file_id"] for u in store.list_uploads("alice", "c" * 32)] == [
        "f2.txt",
        "f1.txt",
        "f0.txt",
    ]
    assert len(store.list_uploads("alice", limit=2)) == 2


# ---- one user can never reach another's rows ----------------------------------------------------

READS = {  # every store method that returns user data, called as bob for alice's rows
    "get_document": lambda s: s.get_document("bob", JD),
    "get_flags": lambda s: s.get_flags("bob", JD),
    "get_upload": lambda s: s.get_upload("bob", "f1.txt"),
    "list_uploads": lambda s: s.list_uploads("bob"),
    "fit_results": lambda s: s.fit_results("bob"),
    "get_job": lambda s: s.get_job("bob", JD),
    "get_report": lambda s: s.get_report("bob", "r" * 32),
    "get_draft": lambda s: s.get_draft("bob", DRAFT),
    "get_memory": lambda s: s.get_memory("bob"),
}
WRITES = {  # methods that change rows: bob's call must leave alice's rows alone
    "clear_reading": lambda s: s.clear_reading("bob", CV, JD),
    "delete_document": lambda s: s.delete_document("bob", JD),
    "delete_fit_result": lambda s: s.delete_fit_result("bob", CV, JD),
    "delete_job": lambda s: s.delete_job("bob", JD),
    "release_send": lambda s: s.release_send("bob", JD),
    "finish_send": lambda s: s.finish_send("bob", JD, "smtp"),
}
CREATES = {  # methods that only add rows under the caller's own user id
    "put_upload", "ensure_document", "put_document", "put_fit_result", "put_report",
    "put_memory", "put_job", "put_draft", "claim_send", "close",
}  # fmt: skip
DRAFT = "d1"


@pytest.fixture
def alices(store):
    seed(store)
    store.put_upload("alice", "f1.txt", "jd", "job.txt")
    store.put_report("alice", "r" * 32, "# alice's report")
    store.put_memory("alice", "hash", "job", 80, "strong_fit")
    global DRAFT
    DRAFT = store.put_draft("alice", JD, "hr@example.test", "hi", "body")
    store.claim_send("alice", JD, DRAFT)
    return store


@pytest.mark.parametrize("name", sorted(READS))
def test_bob_reads_nothing_of_alices(alices, name):
    assert READS[name](alices) in (None, [], {})


@pytest.mark.parametrize("name", sorted(WRITES))
def test_bobs_changes_leave_alices_rows_alone(alices, name):
    before = {
        "doc": alices.get_document("alice", JD),
        "job": alices.get_job("alice", JD),
        "scores": len(alices.fit_results("alice")),
        "claimed": alices.claim_send("alice", JD, DRAFT),  # still claimed: a second claim fails
    }
    WRITES[name](alices)
    assert alices.get_document("alice", JD) == before["doc"]
    assert alices.get_job("alice", JD) == before["job"]
    assert len(alices.fit_results("alice")) == before["scores"]
    assert alices.claim_send("alice", JD, DRAFT) is before["claimed"] is False


def test_every_store_method_is_covered_by_the_isolation_tests():
    """A new public method with no entry above fails here, so it cannot skip the isolation check."""
    public = {
        n for n, f in inspect.getmembers(WorkStore, inspect.isfunction) if not n.startswith("_")
    }
    assert public == set(READS) | set(WRITES) | CREATES


def test_this_sqlite_is_new_enough_for_strict_tables():
    assert sqlite3.sqlite_version_info >= (3, 37)  # STRICT tables need it
