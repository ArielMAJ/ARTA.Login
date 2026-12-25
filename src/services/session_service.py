"""
Which logins work. The token says who it is and when it ends for good, and Redis says if
it still counts: it ends by itself without use, and when the person logs out. Each project
has its own, so logging in to one doesn't end the login of another.
"""

from collections.abc import Callable
from enum import IntEnum
from typing import Any
from uuid import uuid4

from src.configs.projects import Project
from src.exceptions.http_exceptions import SessionsUnavailableException
from src.utils import redis_client


UNLOCKED_SECONDS = 15 * 60


class SessionState(IntEnum):
    ENDED = 0
    ACTIVE = 1
    REPLACED = 2


# Checks and renews in one operation, so that what ended doesn't come back
USE = """
local current = redis.call('GET', KEYS[1])
if not current then return 0 end
if current ~= ARGV[1] then return 2 end
redis.call('EXPIRE', KEYS[1], ARGV[2])
return 1
"""
END = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""


async def _ask(action: Callable[[Any], Any]) -> Any:
    try:
        return await redis_client.ask(action)
    except redis_client.RedisUnavailable:
        raise SessionsUnavailableException() from None


def _key(project: Project, user_id: int, login_id: str) -> str:
    """With one login for each account, they all have the same key, and the last wins."""
    key = f"login:session:{project.id}:{user_id}"
    return key if project.one_login else f"{key}:{login_id}"


class SessionService:
    @staticmethod
    async def start(project: Project, user_id: int) -> str:
        """Returns the id of the new login."""
        login_id = uuid4().hex
        key = _key(project, user_id, login_id)
        await _ask(lambda redis: redis.set(key, login_id, ex=project.idle_minutes * 60))
        return login_id

    @staticmethod
    async def use(project: Project, user_id: int, login_id: str) -> SessionState:
        key = _key(project, user_id, login_id)
        idle_seconds = project.idle_minutes * 60
        return SessionState(
            await _ask(lambda redis: redis.eval(USE, 1, key, login_id, idle_seconds))
        )

    @staticmethod
    async def end(project: Project, user_id: int, login_id: str) -> None:
        """Only this one, so that an old token can't end a new login."""
        key = _key(project, user_id, login_id)
        await _ask(lambda redis: redis.eval(END, 1, key, login_id))

    @staticmethod
    async def unlock(project: Project, login_id: str) -> None:
        """The person wrote the password again, for what a stolen session can't do."""
        key = f"login:unlocked:{project.id}:{login_id}"
        await _ask(lambda redis: redis.set(key, "1", ex=UNLOCKED_SECONDS))

    @staticmethod
    async def is_unlocked(project: Project, login_id: str) -> bool:
        key = f"login:unlocked:{project.id}:{login_id}"
        return bool(await _ask(lambda redis: redis.exists(key)))

    @staticmethod
    async def is_available() -> bool:
        try:
            return bool(await _ask(lambda redis: redis.ping()))
        except SessionsUnavailableException:
            return False
