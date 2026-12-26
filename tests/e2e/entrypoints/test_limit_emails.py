"""The email about an app that reached one of its limits."""

from uuid import uuid4

import httpx
import pytest

from src.configs.envs import Config
from src.entrypoints import alerts
from src.services import limit_service, owner_service
from src.services.notification_service import NotificationService
from src.utils import redis_client
from tests.e2e.entrypoints.test_projects import (
    apps,
    database,
    email,
    office,
    outbox,
    shop,
)
from tests.e2e.entrypoints.test_who_gets_in import rule, why

__all__ = ["apps", "database", "email", "office", "outbox", "shop"]
pytestmark = pytest.mark.anyio
ACCOUNTS = "Shop reached its limit of accounts"
ONLINE = "Shop reached its limit of people logged in"


@pytest.fixture
async def told(monkeypatch):
    """The emails that went out. Those about new accounts are off."""
    emails: list[dict] = []

    async def send(url, body, _):
        assert url == "http://mail/reports"
        emails.append(body)
        return httpx.Response(200)

    async def only_limits(name):
        return name == switch and await is_on(name)

    is_on, switch = owner_service.OwnerService.is_on, uuid4().hex
    monkeypatch.setattr(owner_service, "_post", send)
    monkeypatch.setattr(owner_service.OwnerService, "is_on", only_limits)
    for module in (limit_service, alerts):
        monkeypatch.setattr(module, "LIMIT_EMAILS", switch)
    monkeypatch.setattr(NotificationService, "settings_of", lambda _: None)
    monkeypatch.setattr(Config.NOTIFICATIONS, "URL", "http://mail")
    monkeypatch.setattr(Config.NOTIFICATIONS, "API_KEY", "key")
    await forget()
    return emails


async def forget():
    """As if a day went by."""
    await redis_client.ask(
        lambda redis: [redis.delete(key) for key in redis.scan_iter("limit:told:*")]
    )


def subjects(emails):
    return [one["subject"] for one in emails]


async def test_the_last_account_tells_and_the_refused_ones_dont_repeat_it(
    office, shop, email, told
):
    await rule(office, max_accounts=2)
    await shop.register("a" + email)
    assert told == []
    assert (await shop.register("b" + email)).status_code == 200
    assert subjects(told) == [ACCOUNTS]
    assert told[0]["parts"] == [{"title": "Shop", "rows": [["Limit", "2"]]}]
    for _ in range(3):
        assert why(await shop.register("c" + email)) == "accounts_full"
    assert len(told) == 1
    # Another limit is another email, and so is another day
    await rule(office, max_accounts=3)
    await shop.register("c" + email)
    assert len(told) == 2
    await forget()
    await shop.register("d" + email)
    assert subjects(told) == [ACCOUNTS] * 3


async def test_an_app_that_was_closed_on_purpose(office, shop, email, told):
    await rule(office, max_accounts=0)
    assert why(await shop.register(email)) == "accounts_full"
    assert told == []


async def test_the_last_one_to_log_in_tells(office, shop, email, told):
    people = [f"{n}{email}" for n in range(3)]
    for one in people:
        await shop.register(one)
    await rule(office, max_online=2)
    await shop.log_in(people[0])
    # The same person again doesn't take another place
    await shop.log_in(people[0])
    assert told == []
    assert (await shop.log_in(people[1])).status_code == 200
    assert subjects(told) == [ONLINE]
    assert why(await shop.log_in(people[2])) == "too_many_people"
    assert len(told) == 1


async def test_nothing_without_a_limit(shop, email, told):
    await shop.register(email)
    await shop.log_in(email)
    assert told == []


async def test_turned_off_and_on(office, shop, email, told):
    await rule(office, max_accounts=1)
    off = {"limits": False, "by": "arta:ada"}
    assert (await office.ask("PUT", "/alerts", json=off)).json()["limits"] is False
    await shop.register(email)
    assert told == []
    on = {**off, "limits": True}
    assert (await office.ask("PUT", "/alerts", json=on)).json()["limits"] is True
    # Nothing was sent, so the next one that is refused still tells it
    await shop.register("other" + email)
    assert subjects(told) == [ACCOUNTS]


async def test_an_email_that_fails_is_told_the_next_time(
    office, shop, email, told, monkeypatch
):
    works = owner_service._post

    async def fail(*_):
        raise httpx.ConnectError("no")

    monkeypatch.setattr(owner_service, "_post", fail)
    await rule(office, max_accounts=1)
    assert (await shop.register(email)).status_code == 200
    monkeypatch.setattr(owner_service, "_post", works)
    assert why(await shop.register("other" + email)) == "accounts_full"
    assert subjects(told) == [ACCOUNTS]
