from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    """Small in-memory sliding-window limiter for one appliance host."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._last_sweep = time.monotonic()

    def allow(self, key: str, client: str, limit: int, *, window_seconds: float = 60.0) -> bool:
        now = time.monotonic()
        bucket_key = (key, client)
        with self._lock:
            bucket = self._events[bucket_key]
            cutoff = now - window_seconds
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= max(limit, 1):
                return False
            bucket.append(now)
            if now - self._last_sweep > 300:
                self._sweep(cutoff)
                self._last_sweep = now
            return True

    def _sweep(self, cutoff: float) -> None:
        for key in list(self._events):
            bucket = self._events[key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if not bucket:
                self._events.pop(key, None)
