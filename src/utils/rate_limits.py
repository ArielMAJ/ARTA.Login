"""
Refuses requests when there are too many. Each instance counts on its own, in memory, so
the numbers are per instance.
"""

import os
import time
from hashlib import sha256

from fastapi import HTTPException, Request, status

MAX_KEYS = 10_000


class RateLimit:
    def __init__(self, times: int, seconds: int = 60):
        self.times = times
        self.seconds = seconds
        self._windows: dict[str, tuple[float, int]] = {}
        """When each key starts again, and how many times it was used until then"""

    def consume(self, key: str) -> None:
        """Counts one use, and refuses it when there were too many."""
        now = time.monotonic()
        ends_at, used = self._windows.get(key, (0, 0))
        if now >= ends_at:
            self._make_room(now)
            ends_at, used = now + self.seconds, 0
        if used >= self.times:
            wait = int(ends_at - now) + 1
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                [{"msg": f"Too many requests. Wait {wait} seconds."}],
                headers={"Retry-After": str(wait)},
            )
        self._windows[key] = (ends_at, used + 1)

    def _make_room(self, now: float) -> None:
        if len(self._windows) < MAX_KEYS:
            return
        self._windows = {k: v for k, v in self._windows.items() if v[0] > now}
        if len(self._windows) >= MAX_KEYS:
            self._windows.clear()


def address_of(request: Request) -> str:
    # Vercel sets this one and replaces what the client sends. Elsewhere it can be a lie.
    if os.getenv("VERCEL") and "x-real-ip" in request.headers:
        return request.headers["x-real-ip"]
    return request.client.host if request.client else "unknown"


LOGIN = RateLimit(30, 15 * 60)
"""Tries to log in to one account, whoever is trying"""
REGISTER = RateLimit(200, 60 * 60)
"""New accounts, whoever is creating them"""
PASSWORD = RateLimit(10, 15 * 60)
"""One person writing the current password to change the account"""
RESET = RateLimit(5, 60 * 60)
"""Asking to reset the password of one email, with or without an account"""
CONFIRMATION = RateLimit(5, 60 * 60)
"""One person asking for another link to confirm the email"""
REQUESTS = RateLimit(600)
"""Requests of one session, or of one address without a session"""


def requests_limit_dependency(request: Request) -> None:
    session = request.headers.get("authorization")
    # The session itself isn't kept, and a long one doesn't fill the memory
    key = sha256(session.encode()).hexdigest() if session else address_of(request)
    REQUESTS.consume(key)


def register_limit_dependency() -> None:
    REGISTER.consume("")
