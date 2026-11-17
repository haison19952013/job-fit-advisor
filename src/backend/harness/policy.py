"""The scope matrix (plan section 4.3) and the per-process credentials built from it.

Least privilege: no agent holds all of private data (CV), untrusted content (JDs, web pages) and
an outbound channel (web, email). No LLM agent holds `memory:write`.
"""

import secrets

from src.config import Settings

from .audit import AuditLog
from .auth import AgentCredential, AgentDirectory, hash_token
from .core import Harness
from .registry import ToolRegistry

AGENT_SCOPES: dict[str, frozenset[str]] = {
    "analyst": frozenset(
        {"cv:read", "jd:read", "db:read", "fit:write", "report:write", "memory:read"}
    ),
    "researcher": frozenset({"web:read", "web:search", "db:read", "db:write"}),
    "application": frozenset(
        {"email:draft", "email:send", "calendar:write", "memory:read", "approval:request"}
    ),
}


def user_hash_map(settings: Settings) -> dict[str, str]:
    """sha256(api_key) -> user_id, for the auth middleware and harness step 2."""
    return {hash_token(k.get_secret_value()): uid for uid, k in settings.user_api_keys.items()}


def build_harness(
    registry: ToolRegistry, settings: Settings, audit_path: str | None = None
) -> tuple[Harness, dict[str, str]]:
    """Create a harness plus the agent service tokens.

    Agent tokens are random per process and held only in memory by the ADK plugin, so there is
    nothing to configure or leak; the directory keeps only their hashes.
    """
    tokens = {agent: secrets.token_urlsafe(32) for agent in AGENT_SCOPES}
    agents = {
        agent: AgentCredential(hash_token(tokens[agent]), scopes)
        for agent, scopes in AGENT_SCOPES.items()
    }
    directory = AgentDirectory(agents, user_hash_map(settings))
    audit = AuditLog(audit_path or settings.app_db)
    return Harness(registry, directory, audit), tokens
