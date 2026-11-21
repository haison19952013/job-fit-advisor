"""Single source of truth for project paths. Import from here instead of building paths ad hoc.

from src.paths import ROOT, AGENTS_DIR, DATA_DIR
"""

from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
ROOT = SRC_DIR.parent
BACKEND_DIR = SRC_DIR / "backend"
AGENTS_DIR = BACKEND_DIR / "agents"
FRONTEND_DIR = SRC_DIR / "frontend"
DATA_DIR = ROOT / "data"
CVS_DIR = DATA_DIR / "cvs"  # CV files the parse tool may read (by file name only)
JDS_DIR = DATA_DIR / "jds"
UPLOADS_DIR = (
    DATA_DIR / "uploads"
)  # per-user uploaded files: uploads/<user_id>/<file_id>; gitignored
OUTBOX_DIR = DATA_DIR / "outbox"  # sent mail when no SMTP host is set; gitignored
USERS_FILE = DATA_DIR / "users.json"  # who may call the backend (hashed API keys); gitignored
SESSIONS_DB = DATA_DIR / "sessions.db"  # chat sessions (ADK SqliteSessionService); gitignored
EVAL_DIR = SRC_DIR / "eval"
SECURITY_TESTS_DIR = ROOT / "security_tests"
OPS_DIR = SRC_DIR / "ops"
DOCS_DIR = ROOT / "docs"

ENV_FILE = ROOT / ".env"
