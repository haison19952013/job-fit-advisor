"""Shim: user setup lives in src/deployment/add_user.py.

uv run python scripts/add_user.py demo-user
"""

import sys

from src.deployment.add_user import main

if __name__ == "__main__":
    sys.exit(main())
