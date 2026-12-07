"""A small in-process sliding-window rate limiter for the auth endpoints.

State is per process: behind several replicas each one counts separately, so also rate limit at
your reverse proxy / API gateway if you need a hard global limit.
"""

import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, Request

from app import db
from app.auth import current_user


class RateLimiter:
    def __init__(
        self, limit: int, window_seconds: float = 60.0, message: str = "Too many attempts. Please wait and try again."
    ):
        self.limit = limit
        self.window = window_seconds
        self.message = message
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        """Record an attempt for ``key``; raise 429 once it exceeds the limit."""
        if self.limit <= 0:
            return
        now = time.monotonic()
        hits = self._hits[key]
        while hits and now - hits[0] > self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            retry_after = max(1, int(self.window - (now - hits[0])))
            raise HTTPException(429, self.message, headers={"Retry-After": str(retry_after)})
        hits.append(now)
        if len(self._hits) > 10_000:  # bound memory: forget clients whose window has fully expired
            for k in [k for k, v in self._hits.items() if not v or now - v[-1] > self.window]:
                del self._hits[k]


def auth_rate_limit(request: Request) -> None:
    """FastAPI dependency: limit attempts per client IP."""
    client = request.client.host if request.client else "unknown"
    request.app.state.auth_limiter.check(client)


async def chat_rate_limit(request: Request, user: db.User = Depends(current_user)) -> None:
    """FastAPI dependency: limit questions per signed-in user (each one costs model calls)."""
    request.app.state.chat_limiter.check(user.id)


async def upload_rate_limit(request: Request, user: db.User = Depends(current_user)) -> None:
    """FastAPI dependency: limit upload requests per signed-in user."""
    request.app.state.upload_limiter.check(user.id)


async def feedback_rate_limit(request: Request, user: db.User = Depends(current_user)) -> None:
    """FastAPI dependency: limit thumbs up / down clicks per signed-in user."""
    request.app.state.feedback_limiter.check(user.id)
