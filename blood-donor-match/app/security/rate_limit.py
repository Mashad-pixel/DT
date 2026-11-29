"""Thread-safe sliding-window rate limiter for login endpoint protection."""

from collections import deque
from math import ceil
import threading
import time


class LoginRateLimiter:
    """Enforces per-key sliding-window request limits on authentication attempts."""

    def __init__(self, *, max_attempts: int, window_seconds: int) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check_and_record(
        self,
        key: str,
        *,
        now: float | None = None,
    ) -> tuple[bool, int]:
        """Return `(allowed, retry_after_seconds)` for the given client bucket key."""
        current = time.monotonic() if now is None else now
        cutoff = current - self.window_seconds

        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = deque()
                self._buckets[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self.max_attempts:
                retry_after = max(1, ceil(self.window_seconds - (current - bucket[0])))
                return False, retry_after

            bucket.append(current)

            # Opportunistic cleanup to keep memory bounded
            if len(self._buckets) > 2048:
                stale_keys = [
                    k for k, q in self._buckets.items() if not q or q[-1] <= cutoff
                ]
                for stale_key in stale_keys:
                    self._buckets.pop(stale_key, None)

            return True, 0
