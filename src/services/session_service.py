"""
Which logins work. The token says who it is and when it ends for good, and Redis says if
it still counts: it ends by itself without use, and when the person logs out. Each project
has its own, so logging in to one doesn't end the login of another.
"""

from collections.abc import Callable
from enum import IntEnum
from time import time
from typing import Any
from uuid import uuid4

from src.configs.projects import Project
from src.exceptions.http_exceptions import (
    NotLetInException,
    SessionsUnavailableException,
)
from src.services.limit_service import Limit, LimitService
from src.utils import redis_client


class SessionState(IntEnum):
    ENDED = 0
    ACTIVE = 1
    REPLACED = 2


# Who is in: each account, with the time when its login ends without use. It is changed
# together with the login, so that the two never disagree
_REMEMBER = """
redis.call('ZADD', KEYS[2], ARGV[3] + ARGV[2], ARGV[4])
if redis.call('TTL', KEYS[2]) < tonumber(ARGV[2]) then
  redis.call('EXPIRE', KEYS[2], ARGV[2])
end
"""
# Counts and enters in one operation, or two people could take the last place
START = f"""
redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', ARGV[3])
local most = tonumber(ARGV[5])
if most > 0 and not redis.call('ZSCORE', KEYS[2], ARGV[4])
  and redis.call('ZCARD', KEYS[2]) >= most then return 0 end
local before = redis.call('ZCARD', KEYS[2])
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
{_REMEMBER}
local after = redis.call('ZCARD', KEYS[2])
if most > 0 and after > before and after >= most then return 2 end
return 1
"""
"""0 when there is no room, and 2 when it was the last place"""
# Checks and renews in one operation, so that what ended doesn't come back
USE = f"""
local current = redis.call('GET', KEYS[1])
if not current then return 0 end
if current ~= ARGV[1] then return 2 end
redis.call('EXPIRE', KEYS[1], ARGV[2])
{_REMEMBER}
return 1
"""
# With many logins for each account, one of the others can still be there
END = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if ARGV[3] == '1' then redis.call('ZREM', KEYS[2], ARGV[2]) end
return redis.call('DEL', KEYS[1])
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


def _online(project: Project) -> str:
    return f"login:online:{project.id}"


class SessionService:
    @staticmethod
    async def start(project: Project, user_id: int) -> str:
        """Returns the id of the new login."""
        login_id = uuid4().hex
        keys = _key(project, user_id, login_id), _online(project)
        idle, now, most = project.idle_minutes * 60, int(time()), project.max_online
        entered = await _ask(
            lambda redis: redis.eval(
                START, 2, *keys, login_id, idle, now, user_id, most or 0
            )
        )
        if entered != 1:
            await LimitService.reached(project, Limit.ONLINE)
        if not entered:
            raise NotLetInException("too_many_people")
        return login_id

    @staticmethod
    async def use(project: Project, user_id: int, login_id: str) -> SessionState:
        keys = _key(project, user_id, login_id), _online(project)
        idle, now = project.idle_minutes * 60, int(time())
        return SessionState(
            await _ask(
                lambda redis: redis.eval(USE, 2, *keys, login_id, idle, now, user_id)
            )
        )

    @staticmethod
    async def end(project: Project, user_id: int, login_id: str) -> None:
        """Only this one, so that an old token can't end a new login."""
        keys = _key(project, user_id, login_id), _online(project)
        only = int(project.one_login)
        await _ask(lambda redis: redis.eval(END, 2, *keys, login_id, user_id, only))

    @staticmethod
    async def online(project: Project) -> int:
        """How many people have a login that works now."""
        now = int(time())
        return await _ask(
            lambda redis: redis.zcount(_online(project), f"({now}", "+inf")
        )

    @staticmethod
    async def who_is_online(project: Project) -> list[int]:
        found = await _ask(lambda redis: redis.zrange(_online(project), 0, -1))
        return [int(user_id) for user_id in found]

    @staticmethod
    async def give_places_back(project: Project, user_ids: list[int]) -> None:
        """Of people whose login doesn't open the app anymore."""
        if user_ids:
            await _ask(lambda redis: redis.zrem(_online(project), *user_ids))

    @staticmethod
    async def is_available() -> bool:
        try:
            return bool(await _ask(lambda redis: redis.ping()))
        except SessionsUnavailableException:
            return False
