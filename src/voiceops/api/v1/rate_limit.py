"""In-memory sliding-window rate limiting for VoiceOPS API endpoints.

Note: Counters live in process memory and reset on server restart.
For multi-worker/distributed deployments, move counters to Redis.
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, status

from voiceops.api.v1.dependencies import get_current_user

WINDOW_SECONDS = 60.0
MAX_TRACKED_KEYS = 10_000


class RateLimiter:
    """Thread-safe sliding-window limiter with bounded memory."""

    def __init__(
        self,
        max_calls: int,
        window: float = WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = MAX_TRACKED_KEYS,
    ) -> None:
        if max_calls < 1:
            raise ValueError("max_calls must be at least 1.")
        if window <= 0:
            raise ValueError("window must be positive.")

        self._max_calls = max_calls
        self._window = window
        self._clock = clock
        self._max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> float:
        """Return 0.0 if allowed, otherwise seconds until the next slot opens."""

        with self._lock:
            now = self._clock()
            hits = self._hits.get(key)

            if hits is None:
                if len(self._hits) >= self._max_keys:
                    self._prune(now)
                hits = self._hits[key] = deque()

            while hits and now - hits[0] >= self._window:
                hits.popleft()

            if len(hits) >= self._max_calls:
                return self._window - (now - hits[0])

            hits.append(now)
            return 0.0

    def reset(self) -> None:
        """Clear all tracked counters (useful in automated tests)."""

        with self._lock:
            self._hits.clear()

    def _prune(self, now: float) -> None:
        idle = [
            key
            for key, hits in self._hits.items()
            if not hits or now - hits[-1] >= self._window
        ]
        for key in idle:
            del self._hits[key]

        if len(self._hits) >= self._max_keys:
            oldest = min(self._hits, key=lambda k: self._hits[k][-1])
            del self._hits[oldest]


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def make_ip_rate_limit(
    max_calls: int,
    window: float = WINDOW_SECONDS,
    clock: Callable[[], float] = time.monotonic,
):
    """Build a FastAPI dependency that limits requests per client IP."""

    limiter = RateLimiter(max_calls=max_calls, window=window, clock=clock)

    def dependency(request: Request) -> None:
        wait = limiter.check(_client_ip(request))
        if wait > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please wait a moment and try again.",
                headers={"Retry-After": str(max(1, math.ceil(wait)))},
            )

    dependency.limiter = limiter  # type: ignore[attr-defined]
    return dependency


def make_user_rate_limit(
    *,
    per_user: int,
    per_ip: int,
    window: float = WINDOW_SECONDS,
    clock: Callable[[], float] = time.monotonic,
):
    """Build a FastAPI dependency enforcing both per-user and per-IP caps."""

    user_limiter = RateLimiter(max_calls=per_user, window=window, clock=clock)
    ip_limiter = RateLimiter(max_calls=per_ip, window=window, clock=clock)

    def dependency(
        request: Request,
        current_user=Depends(get_current_user),
    ) -> None:
        wait = user_limiter.check(str(current_user.id))
        if wait == 0:
            wait = ip_limiter.check(_client_ip(request))

        if wait > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please wait a moment and try again.",
                headers={"Retry-After": str(max(1, math.ceil(wait)))},
            )

    dependency.user_limiter = user_limiter  # type: ignore[attr-defined]
    dependency.ip_limiter = ip_limiter  # type: ignore[attr-defined]
    return dependency


# Generous limits so normal interactive chat and live voice turns are never blocked.
login_rate_limit = make_ip_rate_limit(max_calls=15)
chat_rate_limit = make_user_rate_limit(per_user=30, per_ip=60)
voice_token_rate_limit = make_user_rate_limit(per_user=15, per_ip=30)
transcribe_rate_limit = make_user_rate_limit(per_user=20, per_ip=40)
voice_internal_rate_limit = make_ip_rate_limit(max_calls=60)

ALL_LIMITERS = (
    login_rate_limit.limiter,
    chat_rate_limit.user_limiter,
    chat_rate_limit.ip_limiter,
    voice_token_rate_limit.user_limiter,
    voice_token_rate_limit.ip_limiter,
    transcribe_rate_limit.user_limiter,
    transcribe_rate_limit.ip_limiter,
    voice_internal_rate_limit.limiter,
)


def reset_all_limiters() -> None:
    """Reset all module-level rate limiters."""

    for limiter in ALL_LIMITERS:
        limiter.reset()
