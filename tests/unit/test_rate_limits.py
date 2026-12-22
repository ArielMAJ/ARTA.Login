import pytest
from fastapi import HTTPException

from src.utils import rate_limits
from src.utils.rate_limits import RateLimit


def test_refuses_what_passes_the_limit_until_the_window_ends(monkeypatch):
    now = 1000.0
    monkeypatch.setattr(rate_limits.time, "monotonic", lambda: now)
    limit = RateLimit(times=2, seconds=60)
    limit.consume("a")
    limit.consume("a")
    with pytest.raises(HTTPException) as refused:
        limit.consume("a")
    assert refused.value.status_code == 429
    assert int(refused.value.headers["Retry-After"]) > 0
    limit.consume("b")

    now += 60
    limit.consume("a")


def test_forgets_old_keys(monkeypatch):
    monkeypatch.setattr(rate_limits, "MAX_KEYS", 3)
    limit = RateLimit(times=1)
    for key in "abcdef":
        limit.consume(key)
    assert len(limit._windows) <= 3
