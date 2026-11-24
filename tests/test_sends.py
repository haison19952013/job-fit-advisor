"""The one allowed send per job, now a column of `drafts` (the claim) instead of its own table."""

import sqlite3

import pytest

from src.backend.services.store import WorkStore

JD, OTHER_JD = "jd:x.txt", "jd:y.txt"


@pytest.fixture
def store():
    s = WorkStore(":memory:")
    s.put_document("alice", JD, "jd", "Apply: hr@example.test")
    s.put_document("alice", OTHER_JD, "jd", "another job")
    yield s
    s.close()


def draft(store, jd=JD, user="alice"):
    return store.put_draft(user, jd, "hr@example.test", "Application", "Dear team")


def test_one_job_can_be_sent_once_even_with_two_drafts(store):
    first, second = draft(store), draft(store)
    assert store.claim_send("alice", JD, first) is True
    assert store.claim_send("alice", JD, second) is False  # another draft of the same job
    assert store.claim_send("alice", JD, first) is False  # and the same draft cannot go twice


def test_a_failed_send_gives_the_claim_back_to_any_draft(store):
    first, second = draft(store), draft(store)
    store.claim_send("alice", JD, first)
    store.release_send("alice", JD)
    assert store.claim_send("alice", JD, second) is True


def test_each_job_has_its_own_claim(store):
    assert store.claim_send("alice", JD, draft(store)) is True
    assert store.claim_send("alice", OTHER_JD, draft(store, OTHER_JD)) is True


def test_a_claim_needs_a_real_draft_of_that_job(store):
    assert store.claim_send("alice", JD, "made-up") is False
    other = draft(store, OTHER_JD)
    assert store.claim_send("alice", JD, other) is False  # a draft of a different job


def test_scoring_the_job_again_does_not_clear_the_sent_mark(store):
    """The mark is on the draft, which points at the job's document: reading the job again (a
    re-score) leaves it, so a second email cannot slip out."""
    sent = draft(store)
    store.claim_send("alice", JD, sent)
    store.clear_reading("alice", "cv:me.txt", JD)
    assert store.claim_send("alice", JD, draft(store)) is False


def test_the_draft_the_user_approves_never_shows_its_send_state(store):
    """The approval is bound to a hash of the draft's content: the send columns must not leak into it."""
    sent = draft(store)
    before = store.get_draft("alice", sent)
    store.claim_send("alice", JD, sent)
    store.finish_send("alice", JD, "smtp")
    assert store.get_draft("alice", sent) == before
    assert set(before) == {"draft_id", "jd_id", "to", "subject", "body"}


def test_how_it_was_sent_needs_a_claim(store):
    sent = draft(store)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        store._db.raw("UPDATE drafts SET sent_via = 'smtp' WHERE draft_id = ?", (sent,))


def test_another_user_cannot_claim_or_release_alices_send(store):
    sent = draft(store)
    store.put_document("bob", JD, "jd", "bob's own copy")
    assert store.claim_send("bob", JD, sent) is False  # not bob's draft
    store.claim_send("alice", JD, sent)
    store.release_send("bob", JD)  # leaves alice's claim alone
    assert store.claim_send("alice", JD, draft(store)) is False
