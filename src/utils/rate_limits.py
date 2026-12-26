"""
Refuses requests when there are too many. Redis counts for every instance. While it can't,
each instance counts on its own, in memory.
"""

import os
import time
from hashlib import sha256

from fastapi import HTTPException, Request, status

from src.configs.envs import Config
from src.exceptions.http_exceptions import EmailTooSoonException
from src.utils import redis_client

MAX_KEYS = 10_000

# Counts and starts the time in one operation. Answers how many, and how long is left
ADD = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return {count, redis.call('TTL', KEYS[1])}
"""


class RateLimit:
    def __init__(self, times: int, seconds: int = 60, name: str = ""):
        """Without a name, each instance counts on its own."""
        self.times = times
        self.seconds = seconds
        self.name = name
        self._windows: dict[str, tuple[float, int]] = {}
        """When each key starts again, and how many times it was used until then"""

    async def consume(self, key: str) -> None:
        """Counts one use, and refuses it when there were too many."""
        used, wait = await self._add(key)
        if used > self.times:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                [{"msg": f"Too many requests. Wait {wait} seconds."}],
                headers={"Retry-After": str(wait)},
            )

    async def left(self, key: str) -> int:
        """For how many seconds it goes on refusing, without counting a use."""
        try:
            place = self._place(key)
            kept = await redis_client.ask(
                lambda redis: (redis.get(place), redis.ttl(place))
            )
            used, wait = int(kept[0] or 0), kept[1]
        except redis_client.RedisUnavailable:
            ends_at, used = self._windows.get(key, (0, 0))
            wait = int(ends_at - time.monotonic()) + 1
        return max(wait, 0) if used >= self.times else 0

    async def forget(self, key: str) -> None:
        """What was counted didn't happen."""
        self._windows.pop(key, None)
        try:
            await redis_client.ask(lambda redis: redis.delete(self._place(key)))
        except redis_client.RedisUnavailable:
            pass

    def _place(self, key: str) -> str:
        # Emails and addresses don't need to be readable there
        return f"login:limit:{self.name}:{sha256(key.encode()).hexdigest()}"

    async def _add(self, key: str) -> tuple[int, int]:
        if not self.name:
            return self._add_here(key)
        place = self._place(key)
        try:
            used, wait = await redis_client.ask(
                lambda redis: redis.eval(ADD, 1, place, self.seconds)
            )
            return used, max(wait, 1)
        except redis_client.RedisUnavailable:
            return self._add_here(key)

    def _add_here(self, key: str) -> tuple[int, int]:
        now = time.monotonic()
        ends_at, used = self._windows.get(key, (0, 0))
        if now >= ends_at:
            self._make_room(now)
            ends_at, used = now + self.seconds, 0
        self._windows[key] = (ends_at, used + 1)
        return used + 1, int(ends_at - now) + 1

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


LOGIN = RateLimit(30, 15 * 60, name="login")
"""Tries to log in to one account, whoever is trying"""
REGISTER = RateLimit(200, 60 * 60, name="register")
"""New accounts of one project, whoever is creating them"""
PASSWORD = RateLimit(10, 15 * 60, name="password")
"""One person writing the current password to change the account"""
RESET = RateLimit(5, 60 * 60, name="reset")
"""Asking to reset the password of one email, with or without an account"""
LINK_CODE = RateLimit(5, 60 * 60, name="link-code")
"""Codes sent to the email of one account, to connect it to another one"""
CONFIRMATION = RateLimit(5, 60 * 60, name="confirmation")
"""One person asking for another link to confirm the email"""
EMAIL_WAIT = RateLimit(1, Config.EMAIL_WAIT_SECONDS or 1, name="email-wait")
"""Between two emails of the same kind that someone asks for"""
SITE_TRIES = RateLimit(60, 15 * 60, name="site-tries")
"""Forms of the site that one address sends"""
SITE_ACCOUNTS = RateLimit(30, 60 * 60, name="site-accounts")
"""New ARTA accounts of one address, which a whole classroom can share"""
SITE_REQUESTS = RateLimit(300)
"""Pages of the site that one address opens"""
OPENID = RateLimit(600, name="openid")
"""Logins that one app finishes with the ARTA account"""
SERVERS = RateLimit(3000)
"""Requests that the servers of the apps make to the site, by address"""
REQUESTS = RateLimit(600)
"""Requests of one session, or of one address without a session"""
WRONG_KEYS = RateLimit(60)
"""Requests of one address with the key of no project"""


async def ask_email(hourly: RateLimit, who: str) -> None:
    """
    Before an email that someone asks for. Pressing again too early doesn't count for the
    limit of the hour, and the answer says how long is left.
    """
    if Config.EMAIL_WAIT_SECONDS:
        try:
            await EMAIL_WAIT.consume(f"{hourly.name} {who}")
        except HTTPException as error:
            raise EmailTooSoonException(int(error.headers["Retry-After"])) from None
    await hourly.consume(who)


async def begin_wait(hourly: RateLimit, who: str) -> None:
    """After an email that nobody asked for, such as the first of an account."""
    if Config.EMAIL_WAIT_SECONDS:
        await EMAIL_WAIT.consume(f"{hourly.name} {who}")


async def wait_left(hourly: RateLimit, who: str) -> int:
    if not Config.EMAIL_WAIT_SECONDS:
        return 0
    return await EMAIL_WAIT.left(f"{hourly.name} {who}")


async def end_wait(hourly: RateLimit, who: str) -> None:
    """The email wasn't sent, so there is nothing to wait for."""
    await EMAIL_WAIT.forget(f"{hourly.name} {who}")


async def requests_limit_dependency(request: Request) -> None:
    session = request.headers.get("authorization")
    # The session itself isn't kept, and a long one doesn't fill the memory
    key = sha256(session.encode()).hexdigest() if session else address_of(request)
    await REQUESTS.consume(key)
