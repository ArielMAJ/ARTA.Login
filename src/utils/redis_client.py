"""What every instance of this service shares."""

import functools
from collections.abc import Callable
from typing import Any

from fastapi.concurrency import run_in_threadpool
from loguru import logger
from redis import Redis, RedisError
from redis.backoff import NoBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from redis.retry import Retry

from src.configs.envs import Config


class RedisUnavailable(Exception):
    pass


@functools.cache
def client() -> Redis:
    """
    One for the whole instance. It isn't the asynchronous one because Vercel can answer
    each request in another event loop, and those connections belong to only one.
    """
    if not Config.AUTH.REDIS_URL:
        raise RedisConnectionError("REDIS_URL is missing")
    return Redis.from_url(
        Config.AUTH.REDIS_URL,
        decode_responses=True,
        socket_timeout=3,
        socket_connect_timeout=3,
        # Vercel pauses the instances, and their connections end meanwhile
        retry=Retry(NoBackoff(), 1),
        retry_on_error=[RedisConnectionError, RedisTimeoutError],
        health_check_interval=30,
    )


async def ask(action: Callable[[Redis], Any]) -> Any:
    try:
        return await run_in_threadpool(lambda: action(client()))
    except RedisError as error:
        # Only the kind, since the message can have the address of the server
        logger.error(f"Redis failed: {type(error).__name__}")
        raise RedisUnavailable() from None
