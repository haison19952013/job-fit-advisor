"""Step 2: authentication. Who is asking?

Only the user is authenticated: their API key must belong to the `user_id` the session names, so
a call for another user's id is refused (attack A13). The user's scopes are loaded here; step 3
requires every scope on both the agent's side and the user's side.

The agent is not authenticated with a secret. Its identity comes from ADK (`agent_name`), not from
the model, and the harness runs in the same process as the agents, so an agent token would only
authenticate the process to itself. Step 2 just resolves the agent name to its scope set and
refuses names it does not know. (Revisit if tools ever move to separate services.)
"""

from dataclasses import dataclass
from typing import Protocol

from .errors import Denial, Step


class UserLookup(Protocol):
    def lookup(self, api_key: str | None) -> str | None: ...

    def scopes_of(self, user_id: str) -> frozenset[str]: ...


@dataclass(frozen=True)
class Principal:
    """Who is acting: an agent on behalf of a user. A call needs its scope on both sides."""

    agent_id: str
    user_id: str
    agent_scopes: frozenset[str]
    user_scopes: frozenset[str]


class Authenticator:
    def __init__(self, agent_scopes: dict[str, frozenset[str]], users: UserLookup):
        self._agent_scopes = agent_scopes
        self._users = users

    def authenticate(self, agent_id: str, user_id: str, user_key: str | None) -> Principal | Denial:
        scopes = self._agent_scopes.get(agent_id)
        if scopes is None:
            return Denial(Step.AUTH, "unknown_agent", f"no scope set is defined for {agent_id!r}")
        bound_user = self._users.lookup(user_key)
        if bound_user is None:
            return Denial(Step.AUTH, "bad_user_key", "missing or invalid user API key")
        if bound_user != user_id:
            return Denial(Step.AUTH, "user_mismatch", "user API key is not valid for that user_id")
        return Principal(agent_id, user_id, scopes, self._users.scopes_of(user_id))
