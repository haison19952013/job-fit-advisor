"""Step 4: rate limiting. A token bucket per (user, agent, tool).

A denied call consumes nothing, so a flood of rejected calls cannot starve legitimate ones. The user
is part of the key: one user's burst must never use up another user's budget. A cap on a whole run
is ADK's `max_llm_calls`, not this class.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from .errors import Denial, Step
from .spec import RateLimit


@dataclass
class _Bucket:
    tokens: float
    last: float


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._buckets: dict[tuple[str, str, str], _Bucket] = {}
        self._lock = threading.Lock()

    def check(
        self, user_id: str, agent_id: str, tool: str, limit: RateLimit | None
    ) -> Denial | None:
        if limit is None:
            return None
        with self._lock:
            now = self._clock()
            rate = limit.calls / limit.per_seconds
            bucket = self._buckets.setdefault((user_id, agent_id, tool), _Bucket(limit.calls, now))
            bucket.tokens = min(limit.calls, bucket.tokens + (now - bucket.last) * rate)
            bucket.last = now
            if bucket.tokens < 1:
                wait = (1 - bucket.tokens) / rate
                return Denial(
                    Step.RATE_LIMIT,
                    "rate_limited",
                    f"{tool}: limit {limit.calls} per {limit.per_seconds:g}s reached; "
                    f"retry in {wait:.1f}s",
                )
            bucket.tokens -= 1
            return None
