"""Single source of truth for project paths. Import from here instead of building paths ad hoc.

from src.paths import ROOT, AGENTS_DIR, DATA_DIR
"""

from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
ROOT = SRC_DIR.parent
BACKEND_DIR = SRC_DIR / "backend"
AGENTS_DIR = BACKEND_DIR / "agents"
FRONTEND_DIR = SRC_DIR / "frontend"  # the Streamlit frontend
FRONTEND_JS_DIR = SRC_DIR / "frontend-js"  # the Next.js frontend (Node; not a Python package)
DATA_DIR = ROOT / "data"
CVS_DIR = DATA_DIR / "cvs"  # CV files the parse tool may read (by file name only)
JDS_DIR = DATA_DIR / "jds"
OUTBOX_DIR = DATA_DIR / "outbox"  # sent mail when no SMTP host is set; gitignored
EVAL_DIR = SRC_DIR / "eval"
SECURITY_TESTS_DIR = ROOT / "security_tests"
OPS_DIR = SRC_DIR / "ops"
DOCS_DIR = ROOT / "docs"

ENV_FILE = ROOT / ".env"  # secrets only
SETTINGS_FILE = ROOT / "settings.json"  # every other setting (committed)
