"""A small fixed-window rate limiter for authentication endpoints.

Scope, stated honestly: this is an in-process, in-memory limiter. It protects a
single-process academic deployment against online password guessing and signup
flooding. It does NOT survive a restart and is NOT shared between workers, so a
multi-worker or multi-instance deployment would need Redis or an edge rate
limit. That limitation is recorded in docs/PHASE2_SECURITY.md rather than being
papered over with a dependency this project does not otherwise need.

Two counters are kept per endpoint:
  * per client IP      - stops one host hammering many accounts
  * per account key    - stops a distributed attempt against one account

Both must be under their limit for a request to proceed.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status

from app.config import settings


class FixedWindowLimiter:
    def __init__(self, attempts: int, window_seconds: int) -> None:
        self.attempts = attempts
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        hits = self._hits[key]
        cutoff = now - self.window
        while hits and hits[0] < cutoff:
            hits.popleft()
        return hits

    def check(self, key: str) -> int | None:
        """Record an attempt. Returns seconds to wait if the limit is exceeded."""
        now = time.monotonic()
        with self._lock:
            hits = self._prune(key, now)
            if len(hits) >= self.attempts:
                return max(1, int(self.window - (now - hits[0])))
            hits.append(now)
            return None

    def reset(self, key: str) -> None:
        """Clear a key - called after a successful login so an honest user who
        mistyped a few times is not left throttled."""
        with self._lock:
            self._hits.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()


_limiter = FixedWindowLimiter(
    settings.AUTH_RATE_LIMIT_ATTEMPTS, settings.AUTH_RATE_LIMIT_WINDOW_SECONDS
)


def client_ip(request: Request) -> str:
    # X-Forwarded-For is only trusted for the local reverse-proxy case; it is
    # spoofable, which is why the per-account counter exists as well.
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def enforce(request: Request, scope: str, account_key: str | None = None) -> None:
    """Raise 429 when either the IP or the account counter is exhausted."""
    keys = [f"{scope}:ip:{client_ip(request)}"]
    if account_key:
        keys.append(f"{scope}:acct:{account_key.lower()}")

    for key in keys:
        retry_after = _limiter.check(key)
        if retry_after is not None:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many attempts. Please wait and try again.",
                headers={"Retry-After": str(retry_after)},
            )


def clear_on_success(request: Request, scope: str, account_key: str | None = None) -> None:
    _limiter.reset(f"{scope}:ip:{client_ip(request)}")
    if account_key:
        _limiter.reset(f"{scope}:acct:{account_key.lower()}")


def reset_all() -> None:
    """Test helper - keeps one test's attempts from throttling the next."""
    _limiter.clear()
