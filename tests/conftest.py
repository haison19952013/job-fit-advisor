"""Test environment, set before anything from `src` is imported.

- The audit log uses a temp file (not ":memory:"): ADK's agent loader imports the agent package as
  its own top-level module, so the app and a test that imports `src.backend.agents...` get two
  copies of the harness. A shared file lets both see the same audit rows.
- Two users (alice, bob) exist in a temp users file so the auth middleware can be tested.
"""

import json
import os
import tempfile
from pathlib import Path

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
os.environ["USERS_FILE"] = str(_tmp / "users.json")
