from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.utils import rate_limits, redis_client
from src.utils.rate_limits import RateLimit


@pytest.mark.anyio
async def test_refuses_what_passes_the_limit_until_the_window_ends(monkeypatch):
    now = 1000.0
    monkeypatch.setattr(rate_limits.time, "monotonic", lambda: now)
    limit = RateLimit(times=2, seconds=60)
    await limit.consume("a")
    await limit.consume("a")
    with pytest.raises(HTTPException) as refused:
        await limit.consume("a")
    assert refused.value.status_code == 429
    assert int(refused.value.headers["Retry-After"]) > 0
    await limit.consume("b")

    now += 60
    await limit.consume("a")


@pytest.mark.anyio
async def test_forgets_old_keys(monkeypatch):
    monkeypatch.setattr(rate_limits, "MAX_KEYS", 3)
    limit = RateLimit(times=1)
    for key in "abcdef":
        await limit.consume(key)
    assert len(limit._windows) <= 3


@pytest.mark.anyio
async def test_every_instance_counts_together_and_goes_on_without_redis(monkeypatch):
    name = f"test-{uuid4().hex}"
    first, second = (RateLimit(times=2, name=name) for _ in range(2))
    await first.consume("a@b.co")
    await second.consume("a@b.co")
    with pytest.raises(HTTPException):
        await first.consume("a@b.co")
    keys = redis_client.client().keys(f"login:limit:{name}:*")
    assert len(keys) == 1 and "a@b.co" not in keys[0]

    async def broken(_):
        raise redis_client.RedisUnavailable()

    monkeypatch.setattr(redis_client, "ask", broken)
    await first.consume("a@b.co")
