"""In-process sliding-window rate limiting for the app server.

ADR-035 still holds: the deployment has no shared cache, so the limiter is
per process (a multi-worker uvicorn gets ``limit × workers``), which is a
sane ceiling for the endpoints it guards — credential guessing on
``/v1/auth/login`` and ``/v1/auth/token``, account creation, device-code
and password-reset floods, and the anonymous telemetry sink. It is a
brake on abuse, not an accounting system.

Usage, as a route dependency::

    from rate_limit import rate_limited

    @router.post("/login", dependencies=[Depends(rate_limited("auth-login", 10, 60))])

The key is the client IP: the first ``X-Forwarded-For`` value when the
header is present (nginx's ``$proxy_add_x_forwarded_for`` appends the peer
address to whatever the client sent, so a deployment that must not trust
the client-supplied part should set the header to ``$remote_addr``), else
the socket peer. A limited request answers 429 with ``Retry-After``.

``LATENTLAB_RATE_LIMITS=off`` disables every limiter (load tests, test
suites that hammer one endpoint from one address).
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from typing import Callable, Deque, Dict, Optional, Tuple

from fastapi import HTTPException, Request, status

DISABLE_ENV = "LATENTLAB_RATE_LIMITS"
_OFF_VALUES = {"off", "0", "false", "no", "disabled"}


def limits_disabled() -> bool:
    return (os.environ.get(DISABLE_ENV) or "").strip().lower() in _OFF_VALUES


class SlidingWindowLimiter:
    """At most ``limit`` hits per key in any ``window_seconds``-long window.

    Every hit's timestamp is kept (a deque per key, pruned on access), so the
    window slides exactly rather than resetting on a boundary. Thread-safe:
    uvicorn runs sync endpoints on a thread pool.
    """

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 100_000,
    ):
        if limit < 1:
            raise ValueError("limit must be at least 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self.limit = int(limit)
        self.window = float(window_seconds)
        self._clock = clock
        self._max_keys = max_keys
        self._hits: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> Tuple[bool, float]:
        """Record a hit for ``key`` if it is under the limit.

        Returns ``(allowed, retry_after_seconds)``; ``retry_after_seconds``
        is 0 when allowed, else the time until the oldest hit in the window
        expires. A refused hit is NOT recorded, so a client that keeps
        retrying is not locked out for longer than the window.
        """
        now = self._clock()
        cutoff = now - self.window
        with self._lock:
            stamps = self._hits.get(key)
            if stamps is None:
                stamps = deque()
                self._hits[key] = stamps
            while stamps and stamps[0] <= cutoff:
                stamps.popleft()
            if len(stamps) >= self.limit:
                return False, max(stamps[0] + self.window - now, 0.0)
            stamps.append(now)
            if len(self._hits) > self._max_keys:
                self._evict_idle(cutoff)
            return True, 0.0

    def remaining(self, key: str) -> int:
        """Hits ``key`` may still make in the current window (no hit recorded)."""
        cutoff = self._clock() - self.window
        with self._lock:
            stamps = self._hits.get(key)
            if not stamps:
                return self.limit
            live = sum(1 for t in stamps if t > cutoff)
            return max(self.limit - live, 0)

    def reset(self, key: Optional[str] = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)

    def _evict_idle(self, cutoff: float) -> None:
        """Drop keys with no hit inside the window (called under the lock)."""
        for k in [k for k, q in self._hits.items() if not q or q[-1] <= cutoff]:
            del self._hits[k]


def client_ip(request: Request) -> str:
    """The address a limiter keys on: first ``X-Forwarded-For`` hop when the
    header is present, else the socket peer; ``"unknown"`` for neither."""
    forwarded = request.headers.get("x-forwarded-for") or ""
    for part in forwarded.split(","):
        part = part.strip()
        if part:
            return part
    client = request.client
    return (client.host if client and client.host else None) or "unknown"


_LIMITERS: Dict[str, SlidingWindowLimiter] = {}
_REGISTRY_LOCK = threading.Lock()


def get_limiter(name: str, limit: int, window_seconds: float) -> SlidingWindowLimiter:
    """The process-wide limiter registered under ``name`` (created on first
    use with these parameters; later calls with the same name share it)."""
    with _REGISTRY_LOCK:
        limiter = _LIMITERS.get(name)
        if limiter is None:
            limiter = SlidingWindowLimiter(limit, window_seconds)
            _LIMITERS[name] = limiter
        return limiter


def reset_all() -> None:
    """Forget every recorded hit (test isolation)."""
    with _REGISTRY_LOCK:
        for limiter in _LIMITERS.values():
            limiter.reset()


def rate_limited(name: str, limit: int, window_seconds: float) -> Callable[[Request], None]:
    """FastAPI dependency factory: ``limit`` requests per ``window_seconds``
    per client IP for the routes that share ``name``. Answers 429 with a
    ``Retry-After`` header when exceeded."""
    limiter = get_limiter(name, limit, window_seconds)

    def _dependency(request: Request) -> None:
        if limits_disabled():
            return
        allowed, retry_after = limiter.check(client_ip(request))
        if allowed:
            return
        seconds = max(int(math.ceil(retry_after)), 1)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many requests; retry in {seconds} seconds.",
            headers={"Retry-After": str(seconds)},
        )

    # Distinct names keep FastAPI's dependency cache and the OpenAPI schema
    # from conflating limiters for different routes (same trick as
    # app_gating.require_upload_method).
    _dependency.__name__ = f"rate_limited__{name.replace('-', '_')}"
    return _dependency
