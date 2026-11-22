"""Create a backend user (or issue a new key for one) and print the API key once.

    uv run python scripts/add_user.py demo-user --name "Demo User"
    uv run python scripts/add_user.py demo-user --rotate        # new key for an existing user
    uv run python scripts/add_user.py viewer --scopes cv:read,jd:read   # a restricted user

Only a hash of the key is stored in data/users.json. Put the printed key in `.env` as USER_API_KEY so
the launcher can give it to the Streamlit app.
"""

import argparse
import sys

from src.backend.harness.policy import CANDIDATE_SCOPES
from src.backend.harness.users import add_user
from src.config import settings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("user_id")
    parser.add_argument("--name", help="display name")
    parser.add_argument(
        "--scopes",
        help="comma-separated scopes for this user (default: the full candidate set)",
    )
    parser.add_argument("--rotate", action="store_true", help="re-key an existing user")
    args = parser.parse_args()
    scopes = [x.strip() for x in args.scopes.split(",") if x.strip()] if args.scopes else None
    try:
        key = add_user(
            settings.users_file,
            args.user_id,
            scopes or sorted(CANDIDATE_SCOPES),
            args.name,
            rotate=args.rotate,
        )
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"user {args.user_id!r} saved in {settings.users_file}")
    print("API key (shown once, only its hash is stored):")
    print(f"  {key}")
    print(f"Add to .env: USER_API_KEY={key}")
    print(f'And in settings.json: "user_id": "{args.user_id}"')
    return 0


if __name__ == "__main__":
    sys.exit(main())
