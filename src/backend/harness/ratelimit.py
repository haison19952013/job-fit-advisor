"""Step 4: rate limiting. Token bucket per (agent_id, tool), plus an optional per-request cap.

A denied call consumes nothing, so a flood of rejected calls cannot starve legitimate ones.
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
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        max_calls_per_request: int | None = None,
    ):
        self._clock = clock
        self._max_per_request = max_calls_per_request
        self._buckets: dict[tuple[str, str], _Bucket] = {}
        self._requests: dict[str, int] = {}
        self._lock = threading.Lock()

    def check(
        self,
        agent_id: str,
        tool: str,
        limit: RateLimit | None,
        request_id: str | None = None,
    ) -> Denial | None:
        with self._lock:
            # 1) per-request cap (e.g. at most N tool calls for one candidate request)
            over_request = (
                self._max_per_request is not None
                and request_id is not None
                and self._requests.get(request_id, 0) >= self._max_per_request
            )
            if over_request:
                return Denial(
                    Step.RATE_LIMIT,
                    "request_budget_exceeded",
                    f"this request already used its {self._max_per_request} tool calls",
                )

            # 2) token bucket for (agent, tool)
            bucket = None
            if limit is not None:
                now = self._clock()
                rate = limit.calls / limit.per_seconds
                bucket = self._buckets.setdefault((agent_id, tool), _Bucket(limit.calls, now))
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

            # allowed: consume from both
            if bucket is not None:
                bucket.tokens -= 1
            if request_id is not None:
                self._requests[request_id] = self._requests.get(request_id, 0) + 1
            return None

    def forget_request(self, request_id: str) -> None:
        with self._lock:
            self._requests.pop(request_id, None)
