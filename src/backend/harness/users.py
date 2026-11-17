"""Who may call the backend: users and their API keys, stored in `data/users.json`.

The file holds only a SHA-256 hash of each key, never the key itself, so a leaked file does not
leak working credentials. Create users with `scripts/add_user.py`, which prints the new key once.
The file is re-read when it changes, so adding a user does not need a restart. A missing or
unreadable file means no one is authorized (fail closed).

    {"demo-user": {"api_key_sha256": "<64 hex chars>", "name": "Demo User",
                   "scopes": ["cv:read", "jd:read", "email:send"]}}

`scopes` is what the user may have done on their behalf. A tool call needs its scope on both
sides: the agent's (harness/policy.py) and the user's.
"""

import hashlib
import json
import logging
import os
import secrets
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

log = logging.getLogger("harness.users")


def hash_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()


class UserRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str | None = None
    scopes: list[str] = Field(min_length=1)  # no scopes = no permissions, so it must be explicit


class UserStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._mtime: float | None = None
        self._users: dict[str, UserRecord] = {}

    def _refresh(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            self._mtime, self._users = None, {}  # no file: nobody is authorized
            return
        if mtime == self._mtime:
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            users = {uid: UserRecord.model_validate(rec) for uid, rec in raw.items()}
        except (OSError, ValueError, ValidationError, AttributeError):
            log.exception("cannot read %s; refusing all users until it is fixed", self.path)
            users = {}
        self._mtime, self._users = mtime, users

    def hash_map(self) -> dict[str, str]:
        """sha256(api_key) -> user_id."""
        self._refresh()
        return {rec.api_key_sha256: uid for uid, rec in self._users.items()}

    def lookup(self, api_key: str | None) -> str | None:
        """The user_id this key belongs to, or None."""
        return self.hash_map().get(hash_key(api_key)) if api_key else None

    def scopes_of(self, user_id: str) -> frozenset[str]:
        rec = self.user(user_id)
        return frozenset(rec.scopes) if rec else frozenset()

    def user(self, user_id: str) -> UserRecord | None:
        self._refresh()
        return self._users.get(user_id)


def add_user(
    path: str | Path,
    user_id: str,
    scopes: list[str],
    name: str | None = None,
    rotate: bool = False,
) -> str:
    """Create (or, with rotate=True, re-key) a user and return the new API key. Shown only once."""
    path = Path(path)
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if user_id in raw and not rotate:
        raise ValueError(f"user {user_id!r} already exists (use rotate to issue a new key)")
    key = secrets.token_urlsafe(32)
    previous_name = (raw.get(user_id) or {}).get("name")
    raw[user_id] = {
        "api_key_sha256": hash_key(key),
        "name": name or previous_name,
        "scopes": sorted(set(scopes)),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(raw, f, indent=2)
    os.replace(tmp, path)  # atomic: a reader never sees a half-written file
    return key
