"""GET /approvals is read-only and per user: nobody creates or answers an approval through it."""

import pytest
from fastapi.testclient import TestClient

from src.backend.app import app
from src.backend.services.approvals import SqliteApprovalStore
from src.config import settings


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "t.db")
    monkeypatch.setattr(settings, "app_db", path)
    store = SqliteApprovalStore(path)
    store.create("call-a", "alice", "send_application_email", "h1", {"to": "x@y.test"}, 900)
    store.create("call-b", "bob", "send_application_email", "h2", {"to": "z@y.test"}, 900)
    yield store
    store.close()


def test_each_user_sees_only_their_own_approvals(db):
    alice = TestClient(app, headers={"X-API-Key": "alice-key"})
    bob = TestClient(app, headers={"X-API-Key": "bob-key"})
    assert [a["id"] for a in alice.get("/approvals").json()] == ["call-a"]
    assert [a["id"] for a in bob.get("/approvals").json()] == ["call-b"]
    assert alice.get("/approvals").json()[0]["payload"] == {"to": "x@y.test"}


def test_there_is_no_route_to_create_or_decide_an_approval(db):
    alice = TestClient(app, headers={"X-API-Key": "alice-key"})
    assert alice.post("/approvals", json={"action": "x", "payload": {}}).status_code == 405
    assert (
        alice.post("/approvals/call-a/decision", json={"decision": "approved"}).status_code == 404
    )
    assert alice.get("/approvals").json()[0]["status"] == "pending"  # nothing changed


def test_approvals_need_a_key(db):
    assert TestClient(app).get("/approvals").status_code == 401
