"""Create a backend user (or issue a new key for one) and print the API key once.

    uv run python scripts/add_user.py demo-user --name "Demo User"
    uv run python scripts/add_user.py demo-user --rotate        # new key for an existing user
    uv run python scripts/add_user.py viewer --scopes cv:read,jd:read   # a restricted user
    uv run python scripts/add_user.py alice --web-login         # also a password for the Next.js sign-in page
    uv run python scripts/add_user.py bob --web-login --rotate --scopes cv:read,jd:read,...

Only a hash of the key is stored in data/users.json. Put the printed key in `.env` as USER_API_KEY so
the launcher can give it to the Streamlit app, or, with --web-login, give the user a password for the
Next.js sign-in page: the password hash and the key go to data/web_users.json (gitignored), and the
frontend server uses that user's key for that user's calls, so their scopes decide what they may do.
`--web-login` always issues a new key (the old key's hash cannot be turned back into a key), so for an
existing user it needs `--rotate`. The password is asked for (not shown) or read from the environment
variable named by `--password-env` (for scripts).
"""

import argparse
import getpass
import os
import sys

from src.backend.harness.policy import CANDIDATE_SCOPES
from src.backend.harness.users import add_user
from src.config import settings
from src.deployment.web_users import MIN_PASSWORD_CHARS, USERNAME, set_web_user


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("user_id")
    parser.add_argument("--name", help="display name")
    parser.add_argument(
        "--scopes",
        help="comma-separated scopes for this user (default: the full candidate set)",
    )
    parser.add_argument("--rotate", action="store_true", help="re-key an existing user")
    parser.add_argument(
        "--web-login",
        action="store_true",
        help="also set a password for the Next.js sign-in page (data/web_users.json)",
    )
    parser.add_argument(
        "--password-env",
        metavar="VAR",
        help="with --web-login: read the password from this environment variable (default: ask)",
    )
    args = parser.parse_args(argv)
    scopes = [x.strip() for x in args.scopes.split(",") if x.strip()] if args.scopes else None

    password = None
    if args.web_login:
        password = (
            os.environ.get(args.password_env or "")
            if args.password_env
            else getpass.getpass(f"Password for {args.user_id}: ")
        )
        if not password:
            print("error: no password given", file=sys.stderr)
            return 1
        if not args.password_env and getpass.getpass("Again: ") != password:
            print("error: the two passwords differ", file=sys.stderr)
            return 1
        # checked before anything is written, so a bad password leaves no half-made user
        if len(password) < MIN_PASSWORD_CHARS or not USERNAME.match(args.user_id):
            print(
                f"error: the password needs {MIN_PASSWORD_CHARS}+ characters and the user id only "
                "letters, digits, '_', '.', '-'",
                file=sys.stderr,
            )
            return 1
    try:
        key = add_user(
            settings.users_file,
            args.user_id,
            scopes or sorted(CANDIDATE_SCOPES),
            args.name,
            rotate=args.rotate,
        )
        if password is not None:
            set_web_user(settings.web_users_file, args.user_id, password, key, args.name)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"user {args.user_id!r} saved in {settings.users_file}")
    if password is not None:
        print(f"web sign-in saved in {settings.web_users_file} (password hash and key; gitignored)")
        return 0
    print("API key (shown once, only its hash is stored):")
    print(f"  {key}")
    print("Add to .env:")
    print(f"  USER_ID={args.user_id}")
    print(f"  USER_API_KEY={key}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
