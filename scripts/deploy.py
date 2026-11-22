"""Shim: the launcher lives in src/deployment/launcher.py.

uv run python scripts/deploy.py
"""

import sys

from src.deployment.launcher import main

if __name__ == "__main__":
    sys.exit(main())
