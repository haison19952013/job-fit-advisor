"""Experiment 1: the plugin registered on the App fires under get_fast_api_app()."""

import json

from fastapi.testclient import TestClient

import src.backend.adk_plugins.logging_plugin as lp


def test_plugin_fires_and_denies(tmp_path, monkeypatch):
    monkeypatch.setattr(lp, "LOG_FILE", tmp_path / "calls.jsonl")
    from src.backend.main import app

    with TestClient(app) as c:
        assert c.post("/apps/job_fit/users/u1/sessions/s1", json={}).status_code == 200
        r = c.post(
            "/run",
            json={
                "app_name": "job_fit",
                "user_id": "u1",
                "session_id": "s1",
                "new_message": {"role": "user", "parts": [{"text": "go"}]},
            },
        )
    assert r.status_code == 200
    rows = [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text().splitlines()]
    events = [(x["event"], x["tool"]) for x in rows]
    assert ("before", "echo") in events
    assert ("deny", "blocked") in events
    # a denied tool never executes: its response is the plugin's error dict
    blocked_after = next(x for x in rows if x["event"] == "after" and x["tool"] == "blocked")
    assert blocked_after["result"]["error"] == "denied_by_harness"
