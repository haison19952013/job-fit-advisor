"""Single source of truth for project paths. Import from here instead of building paths ad hoc.

from dir import ROOT, AGENTS_DIR, DATA_DIR
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent

BACKEND_DIR = ROOT / "backend"
AGENTS_DIR = BACKEND_DIR / "agents"
FRONTEND_DIR = ROOT / "frontend"
DATA_DIR = ROOT / "data"
EVAL_DIR = ROOT / "eval"
SECURITY_TESTS_DIR = ROOT / "security_tests"
OPS_DIR = ROOT / "ops"
DOCS_DIR = ROOT / "docs"

ENV_FILE = ROOT / ".env"
