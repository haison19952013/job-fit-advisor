"""Web sign-in users for the Next.js frontend: `data/web_users.json` (gitignored).

    {"alice": {"password": "scrypt$16384$8$1$<salt hex>$<hash hex>", "api_key": "...", "name": "Alice"}}

The password is stored only as a scrypt hash (the same parameters the frontend checks it with, see
`src/frontend-js/src/lib/server/web-users.ts`). The API key is the user's own backend key from
`data/users.json`: the frontend server adds it to that user's backend calls, so what a signed-in user
may do is exactly what the backend allows that key (their scopes). The browser never receives it.
Written by `scripts/add_user.py --web-login`; the frontend re-reads the file when it changes.
"""

import hashlib
import json
import os
import re
import secrets
import tempfile
import unicodedata
from pathlib import Path

N, R, P, KEY_LENGTH = 16384, 8, 1, 32
USERNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")  # what the session cookie accepts
MIN_PASSWORD_CHARS = 8


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    key = hashlib.scrypt(
        unicodedata.normalize("NFKC", password).encode(),
        salt=salt,
        n=N,
        r=R,
        p=P,
        dklen=KEY_LENGTH,
        maxmem=128 * N * R * 2,
    )
    return f"scrypt${N}${R}${P}${salt.hex()}${key.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        prefix, n, r, p, salt, expected = stored.split("$")
        if prefix != "scrypt":
            return False
        key = hashlib.scrypt(
            unicodedata.normalize("NFKC", password).encode(),
            salt=bytes.fromhex(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected) // 2,
            maxmem=128 * int(n) * int(r) * 2,
        )
    except ValueError:
        return False
    return secrets.compare_digest(key.hex(), expected)


def set_web_user(
    path: str | Path, user_id: str, password: str, api_key: str, name: str | None = None
) -> None:
    """Create or replace one web sign-in (the file is written atomically)."""
    if not USERNAME.match(user_id):
        raise ValueError("user id may hold only letters, digits, '_', '.' and '-' (max 64)")
    if len(password) < MIN_PASSWORD_CHARS:
        raise ValueError(f"password must have at least {MIN_PASSWORD_CHARS} characters")
    path = Path(path)
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    raw[user_id] = {"password": hash_password(password), "api_key": api_key, "name": name}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(raw, f, indent=2)
    os.replace(tmp, path)
