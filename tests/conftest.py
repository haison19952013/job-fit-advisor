"""Test environment, set before anything from `src` is imported.

- The databases (app, sessions) are temp files, so tests never touch real data. Several apps and
  tests can open the same file and see the same audit rows.
- Two users (alice, bob) exist in a temp users file so the auth middleware can be tested.
"""

import json
import os
import tempfile
from pathlib import Path

import pytest

from src.backend.harness.users import hash_key

_tmp = Path(tempfile.mkdtemp(prefix="jfa-tests-"))
(_tmp / "users.json").write_text(
    json.dumps(
        {
            "alice": {
                "api_key_sha256": hash_key("alice-key"),
                "name": "Alice",
                "scopes": [
                    "jd:read",
                    "cv:read",
                    "db:read",
                    "fit:write",
                    "report:write",
                    "memory:read",
                    "email:send",
                ],
            },
            "bob": {
                "api_key_sha256": hash_key("bob-key"),
                "name": "Bob",
                "scopes": ["jd:read"],
            },
        }
    )
)
os.environ["APP_DB"] = str(_tmp / "app.db")
os.environ["SESSION_DB"] = str(_tmp / "sessions.db")
os.environ["ARTIFACTS_DIR"] = str(_tmp / "artifacts")
os.environ["USERS_FILE"] = str(_tmp / "users.json")
os.environ["QDRANT_URL"] = ""  # no vector database in tests (they pass their own store)
os.environ["OTLP_ENDPOINT"] = ""  # settings.json sends traces to Tempo; tests must not export


@pytest.fixture(autouse=True)
def no_scoring_embedder(monkeypatch):
    """Scoring never loads the real embedding model in tests: without an embedder a score rests on
    the model alone (the old behaviour). A test of the signals passes its own embedder."""
    from src.backend.services import signals

    monkeypatch.setattr(signals, "get_embedder", lambda: None)
