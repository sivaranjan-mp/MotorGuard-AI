"""Thread-safe in-memory sliding-window rate limiter for authentication endpoints."""

from __future__ import annotations

import math
import threading
import time
from collections import defaultdict, deque


class SlidingWindowRateLimiter:
    """Fixed-capacity sliding window rate limiter keyed by client identifier."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def check(
        self,
        key: str,
        *,
        max_attempts: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        """Record an attempt if under limit; return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - float(window_seconds)
        with self._lock:
            bucket = self._events[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_attempts:
                retry_after = max(1, math.ceil(bucket[0] + float(window_seconds) - now))
                return False, retry_after
            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        """Clear all recorded rate-limit windows (intended for test isolation)."""
        with self._lock:
            self._events.clear()

