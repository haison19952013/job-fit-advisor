from fastapi.testclient import TestClient

from src.backend.app import app


def test_approval_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB", str(tmp_path / "t.db"))
    c = TestClient(app, headers={"X-API-Key": "alice-key"})
    aid = c.post(
        "/approvals", json={"action": "send_application_email", "payload": {"a": 1}}
    ).json()["id"]
    assert [a["id"] for a in c.get("/approvals").json()] == [aid]

    r = c.post(f"/approvals/{aid}/decision", json={"decision": "approved"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert c.get("/approvals").json() == []
    # a decision is final: deciding twice is refused
    assert c.post(f"/approvals/{aid}/decision", json={"decision": "rejected"}).status_code == 404


def test_bad_decision_and_extra_fields_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB", str(tmp_path / "t.db"))
    c = TestClient(app, headers={"X-API-Key": "alice-key"})
    aid = c.post("/approvals", json={"action": "x", "payload": {}}).json()["id"]
    assert c.post(f"/approvals/{aid}/decision", json={"decision": "maybe"}).status_code == 422
    assert c.post("/approvals", json={"action": "x", "payload": {}, "extra": 1}).status_code == 422


def test_one_user_cannot_see_or_decide_anothers_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB", str(tmp_path / "t.db"))
    alice = TestClient(app, headers={"X-API-Key": "alice-key"})
    bob = TestClient(app, headers={"X-API-Key": "bob-key"})
    aid = alice.post("/approvals", json={"action": "send_application_email", "payload": {}}).json()[
        "id"
    ]
    assert bob.get("/approvals").json() == []  # not listed for bob
    assert bob.post(f"/approvals/{aid}/decision", json={"decision": "approved"}).status_code == 404
    assert [a["id"] for a in alice.get("/approvals").json()] == [aid]  # still pending for alice
