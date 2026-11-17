"""Test environment, set before anything from `src` is imported.

The audit log uses a temp file (not ":memory:"): ADK's agent loader imports the agent package as
its own top-level module, so the app and a test that imports `src.backend.agents...` get two
copies of the harness. A shared file lets both see the same audit rows.
Two users have API keys so the auth middleware can be tested.
"""

import os
import tempfile
from pathlib import Path

os.environ["APP_DB"] = str(Path(tempfile.mkdtemp(prefix="jfa-tests-")) / "app.db")
os.environ["USER_API_KEYS"] = '{"alice": "alice-key", "bob": "bob-key"}'
