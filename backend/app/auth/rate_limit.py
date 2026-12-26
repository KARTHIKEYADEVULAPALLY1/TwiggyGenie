"""Process-local in-memory rate limiter for single-worker MVP deployment (--workers 1)."""

from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import Request

from app.errors import RateLimitError


class ProcessLocalRateLimiter:
    """Sliding-window rate limiter valid within a single backend worker process.

    Multiple backend workers are unsupported with this MVP counter design (AGENTS.md §1 Rule 10).
    """

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def check(self, bucket: str, client_ip: str) -> None:
        """Record a request hit and raise ``RateLimitError`` when quota is exceeded."""
        if self.max_requests <= 0 or self.window_seconds <= 0:
            return
        now = time.monotonic()
        cutoff = now - self.window_seconds
        key = (bucket, client_ip)
        queue = self._hits[key]
        while queue and queue[0] <= cutoff:
            queue.popleft()
        if len(queue) >= self.max_requests:
            raise RateLimitError(
                "Too many requests. Please try again later.",
                details={"bucket": bucket, "window_seconds": self.window_seconds},
            )
        queue.append(now)


def extract_client_ip(request: Request) -> str:
    """Extract client IP address for process-local rate limiting."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"
