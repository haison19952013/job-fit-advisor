"""Step 6 (thin): what is still missing around running a tool, after ADK and libraries.

Not built here, because it already exists:
  - ADK wraps and runs the tool function.
  - Model-level retry ("the LLM sees the error and calls again with fixed arguments") is ADK's
    `ReflectAndRetryToolPlugin`; register it on the App instead of writing one.
  - Retry with backoff is `tenacity`; timeouts are `asyncio.timeout`.
What is left, and kept small: a policy wrapper for tool implementations that call something slow
or with side effects (HTTP, email, DB writes), and a store that makes a write idempotent.
Recording the result in the audit log is done by the ADK plugin's after/on_error callbacks.
"""

import asyncio
import inspect
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from tenacity import (
    AsyncRetrying,
    RetryError,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)


class RetryableError(Exception):
    """Raise from a tool for a transient failure that is safe to try again."""


class ToolExecutionError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code  # "timeout" | "retries_exhausted"


class IdempotencyStore:
    """Remembers the result of a write by key, so a repeat does not run the side effect twice."""

    def __init__(self) -> None:
        self._results: dict[str, Any] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> tuple[bool, Any]:
        with self._lock:
            return (key in self._results, self._results.get(key))

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            self._results[key] = value


_TRANSIENT = (TimeoutError, ConnectionError, RetryableError)


async def run_with_policy(
    func: Callable[..., Any],
    *args: Any,
    timeout_s: float = 10.0,
    retries: int = 2,
    backoff_s: float = 0.2,
    idempotency_key: str | None = None,
    store: IdempotencyStore | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    **kwargs: Any,
) -> Any:
    if idempotency_key is not None and store is not None:
        seen, previous = store.get(idempotency_key)
        if seen:
            return previous

    async def attempt() -> Any:
        async with asyncio.timeout(timeout_s):
            if inspect.iscoroutinefunction(func):
                return await func(*args, **kwargs)
            # a sync function runs in a worker thread so the timeout can fire; the thread itself
            # cannot be killed, so keep sync tools short
            return await asyncio.to_thread(func, *args, **kwargs)

    retrying = AsyncRetrying(
        stop=stop_after_attempt(retries + 1),
        wait=wait_exponential(multiplier=backoff_s),  # backoff_s, 2*backoff_s, 4*backoff_s...
        retry=retry_if_exception_type(_TRANSIENT),  # anything else (a real bug) propagates at once
        sleep=sleep,
    )
    try:
        result = await retrying(attempt)
    except RetryError as e:
        last = e.last_attempt.exception()
        code = "timeout" if isinstance(last, TimeoutError) else "retries_exhausted"
        raise ToolExecutionError(
            code, f"failed after {retries + 1} attempts: {type(last).__name__}"
        ) from last

    if idempotency_key is not None and store is not None:
        store.put(idempotency_key, result)
    return result
