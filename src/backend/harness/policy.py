"""The scope matrix (plan section 4.3) and how the harness is assembled from it.

Least privilege: no agent holds all of private data (CV), untrusted content (JDs, web pages) and
an outbound channel (web, email). No LLM agent holds `memory:write`.
"""

from src.backend.services.approvals import SqliteApprovalStore
from src.config import Settings

from .audit import AuditLog
from .auth import Authenticator
from .core import Harness
from .registry import ToolRegistry
from .users import UserStore

AGENT_SCOPES: dict[str, frozenset[str]] = {
    # the chat agent: talks to the user and runs the scoring pipeline. It never reads the raw documents (only the untrusted report),
    # holds no email scope (it only *prepares* an application; the Application agent sends, after
    # approval), and cannot write memory. `web:search` only lets it *start* the Research agent
    # (the `researcher` sub-agent); it holds no web tool of its own and fetches nothing.
    # `memory:note` lets it save a short note the user said about themselves (tools/memory_tools.py);
    # the harness refuses a note that does not quote the user. It is not `memory:write`.
    "advisor": frozenset(
        {
            "db:read",
            "fit:write",
            "approval:request",
            "memory:read",
            "memory:note",
            "web:search",
            "chat:suggest",
        }
    ),
    "analyst": frozenset(
        {"cv:read", "jd:read", "db:read", "fit:write", "report:write", "memory:read"}
    ),
    # pipeline steps (agents/workflow/pipeline.py): one agent per step, so each holds only what it needs
    "analyst_intake": frozenset({"cv:read", "jd:read"}),
    "analyst_scoring": frozenset({"cv:read", "jd:read", "fit:write"}),
    # research: the web and the company database (a research source, so web:read). No db scope:
    # db:read would also let it list the user's uploaded files.
    "researcher": frozenset({"web:read", "web:search"}),
    "job_application": frozenset(
        {"email:draft", "email:send", "calendar:write", "memory:read", "approval:request"}
    ),
}

# What an ordinary candidate may have done on their behalf: everything any agent uses. `memory:write`
# is deliberately absent: only the memory service (code) writes memory, never an agent.
CANDIDATE_SCOPES: frozenset[str] = frozenset().union(*AGENT_SCOPES.values())


def build_harness(
    registry: ToolRegistry, settings: Settings, audit_path: str | None = None
) -> Harness:
    """Create a harness: the scope matrix above, users from data/users.json, an audit log."""
    authenticator = Authenticator(AGENT_SCOPES, UserStore(settings.users_file))
    path = audit_path or settings.app_db
    return Harness(registry, authenticator, AuditLog(path), approvals=SqliteApprovalStore(path))
