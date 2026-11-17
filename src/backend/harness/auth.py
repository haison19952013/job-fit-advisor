"""Step 2: authentication. Who is calling, and are they who they claim to be?

Each agent has its own service token (mapped to an agent_id and a scope set). The user is
identified by an API key bound to exactly one user_id, so a call that names another user's
id is rejected (attack A13). Only token hashes are stored.
"""

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime

from .errors import Denial, Step


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class AgentCredential:
    token_hash: str
    scopes: frozenset[str]
    expires_at: datetime | None = None


@dataclass(frozen=True)
class Principal:
    agent_id: str
    user_id: str
    scopes: frozenset[str]


def _matches(token: str, token_hash: str) -> bool:
    return hmac.compare_digest(hash_token(token), token_hash)


class AgentDirectory:
    def __init__(self, agents: dict[str, AgentCredential], users: dict[str, str]):
        """`agents`: agent_id -> credential. `users`: sha256(api_key) -> user_id."""
        self._agents = agents
        self._users = users

    def authenticate(
        self,
        agent_id: str,
        agent_token: str | None,
        user_id: str,
        user_key: str | None,
        now: datetime | None = None,
    ) -> Principal | Denial:
        now = now or datetime.now(UTC)
        cred = self._agents.get(agent_id)
        if cred is None or not agent_token:
            return Denial(
                Step.AUTH, "no_credentials", f"no valid credentials for agent {agent_id!r}"
            )
        # A token that belongs to a different agent fails here, because it is compared against
        # the credential of the agent the call claims to come from.
        if not _matches(agent_token, cred.token_hash):
            return Denial(Step.AUTH, "bad_token", f"invalid token for agent {agent_id!r}")
        if cred.expires_at is not None and now >= cred.expires_at:
            return Denial(Step.AUTH, "expired_token", f"token for agent {agent_id!r} has expired")

        bound_user = self._users.get(hash_token(user_key)) if user_key else None
        if bound_user is None:
            return Denial(Step.AUTH, "bad_user_key", "missing or invalid user API key")
        if bound_user != user_id:
            return Denial(Step.AUTH, "user_mismatch", "user API key is not valid for that user_id")
        return Principal(agent_id=agent_id, user_id=user_id, scopes=cred.scopes)
