from collections import deque
from threading import Lock
import time

from fastapi import Request
from project.config import settings


class AuthRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter for auth endpoints."""

    def __init__(self) -> None:
        self._attempts: dict[str, deque[float]] = {}
        self._lock = Lock()

    def _prune(self, bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def _keys(self, request: Request, identifier: str) -> tuple[str, str]:
        client_ip = request.client.host if request.client else "unknown"
        clean_id = identifier.strip().lower() or "anonymous"
        return f"ip:{client_ip}", f"acct:{client_ip}:{clean_id}"

    def check_allowed(self, request: Request, identifier: str = "") -> int:
        """Return 0 if allowed, or Retry-After seconds if rate-limited."""
        now = time.monotonic()
        window = settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS
        max_attempts = settings.LOGIN_RATE_LIMIT_MAX_ATTEMPTS
        cutoff = now - window

        with self._lock:
            for key in self._keys(request, identifier):
                bucket = self._attempts.get(key)
                if not bucket:
                    continue
                self._prune(bucket, cutoff)
                if len(bucket) >= max_attempts:
                    retry_after = max(1, int(bucket[0] + window - now) + 1)
                    return retry_after
        return 0

    def record_failure(self, request: Request, identifier: str = "") -> None:
        """Record a failed authentication attempt."""
        now = time.monotonic()
        cutoff = now - settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS
        with self._lock:
            for key in self._keys(request, identifier):
                bucket = self._attempts.setdefault(key, deque())
                self._prune(bucket, cutoff)
                bucket.append(now)

    def reset(self, request: Request, identifier: str = "") -> None:
        """Clear rate-limit history for a successful authentication."""
        with self._lock:
            _, acct_key = self._keys(request, identifier)
            self._attempts.pop(acct_key, None)

    def clear_all(self) -> None:
        """Clear all recorded attempts (intended for tests)."""
        with self._lock:
            self._attempts.clear()


auth_rate_limiter = AuthRateLimiter()
