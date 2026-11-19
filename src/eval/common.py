"""Shared setup for the evals: an in-process user and an in-memory harness, audit log and store.

Evals must not write into the application's database, so the audit log and the document store are
both in memory. The user and key exist only inside this process and are never real credentials.
"""

from src.backend.harness.audit import AuditLog
from src.backend.harness.auth import Authenticator
from src.backend.harness.core import Harness
from src.backend.harness.policy import AGENT_SCOPES, CANDIDATE_SCOPES
from src.backend.harness.ratelimit import RateLimiter
from src.backend.harness.registry import ToolRegistry
from src.backend.services.store import WorkStore, set_store
from src.backend.tools.fit_tools import register_fit_tools
from src.backend.tools.parse_tools import register_parse_tools
from src.backend.tools.report_tools import register_report_tools

EVAL_USER, EVAL_KEY = "eval-user", "eval-key"


class _EvalUsers:
    def lookup(self, api_key):
        return EVAL_USER if api_key == EVAL_KEY else None

    def scopes_of(self, user_id):
        return CANDIDATE_SCOPES if user_id == EVAL_USER else frozenset()


def build_eval_harness() -> Harness:
    registry = ToolRegistry()
    register_parse_tools(registry)
    register_fit_tools(registry)
    register_report_tools(registry)
    return Harness(
        registry,
        Authenticator(AGENT_SCOPES, _EvalUsers()),
        AuditLog(":memory:"),
        limiter=RateLimiter(),
    )


def use_memory_store() -> WorkStore:
    store = WorkStore(":memory:")
    set_store(store)
    return store
