"""Small in-process sliding-window rate limiter (per client key).

Good enough for a single API instance. Behind several replicas, put a shared limiter
(e.g. your proxy/CDN, or Redis) in front instead; this one then acts as a per-replica backstop.
"""
from __future__ import annotations

import threading
import time
from collections import deque


class RateLimiter:
    def __init__(self, per_minute: int, window_seconds: float = 60.0, max_keys: int = 10_000):
        self.per_minute = per_minute
        self.window = window_seconds
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.per_minute <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                if len(self._hits) >= self.max_keys:  # bound memory: drop idle clients
                    self._evict(now)
                q = self._hits[key] = deque()
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.per_minute:
                return False
            q.append(now)
            return True

    def _evict(self, now: float) -> None:
        for k in [k for k, q in self._hits.items() if not q or now - q[-1] > self.window]:
            del self._hits[k]
        if len(self._hits) >= self.max_keys:
            self._hits.clear()
