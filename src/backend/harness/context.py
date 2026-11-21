"""Who is making the current HTTP request, carried from the auth middleware to the ADK plugin.

The middleware has already checked the API key. The plugin needs the key again so harness step 2
can verify it against the user_id the session claims. Outside an HTTP request (evals, scripts)
use `user_context(...)`; without it the value is None and step 2 refuses the call.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

current_user_key: ContextVar[str | None] = ContextVar("current_user_key", default=None)

# The chat (session id) the current run belongs to. Every audit row written during the run carries
# it as `trace_id`, including the rows of nested runs (the scoring pipeline, the Research agent),
# so the Logs page can show one chat as one timeline. Set by api/ai.py; None outside a request.
current_trace_id: ContextVar[str | None] = ContextVar("current_trace_id", default=None)


@contextmanager
def user_context(api_key: str) -> Iterator[None]:
    token = current_user_key.set(api_key)
    try:
        yield
    finally:
        current_user_key.reset(token)
