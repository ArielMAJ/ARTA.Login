"""Who can have an account in an app, who can log in to it, and how many."""

import asyncio

import pytest

from src.utils import redis_client
from tests.e2e.entrypoints.test_apps import Caller, apps, database, email
from tests.e2e.entrypoints.test_email_links import outbox
from tests.e2e.entrypoints.test_projects import WHAT, found, office, shop

__all__ = ["apps", "database", "email", "office", "outbox", "pytestmark", "shop"]
pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
async def nobody_inside():
    """The app has the same id in every test."""
    await redis_client.ask(lambda redis: redis.delete("login:online:shop"))


async def rule(office: Caller, status: int = 204, **access) -> None:
    body = {**WHAT, "access": access}
    answer = await office.ask("PUT", "/projects/shop", json=body)
    assert answer.status_code == status, answer.text


def why(answer) -> str:
    assert answer.status_code == 403, answer.text
    return answer.json()["detail"][0]["type"]


async def registration(shop: Caller) -> str | None:
    return (await shop.ask("GET", "/auth/methods")).json().get("registration")


async def test_new_accounts_stop_and_the_others_go_on(office, shop, email):
    assert await registration(shop) is None
    assert (await shop.register(email)).status_code == 200
    await rule(office, who_registers="nobody")
    assert await registration(shop) == "nobody"
    assert why(await shop.register("new" + email)) == "registration_closed"
    assert (await shop.log_in(email)).status_code == 200


async def test_only_the_invited_register(office, shop, email):
    old, invited = "old" + email, "Invited" + email
    await shop.register(old)
    await rule(office, who_registers="list", emails=[f" {invited} ", ""])
    assert (await found(office))["access"]["emails"] == [invited.lower()]
    assert await registration(shop) == "list"
    assert why(await shop.register(email)) == "not_invited"
    assert (await shop.register(invited)).status_code == 200
    for one in (old, invited):
        assert (await shop.log_in(one)).status_code == 200


async def test_only_the_list_enters_and_who_leaves_it_is_out_at_once(
    office, shop, email
):
    other = "other" + email
    for one in (email, other):
        await shop.register(one)
    token = await shop.token(other)
    assert (await shop.ask("GET", "/user/me", token)).status_code == 200
    await rule(office, who_enters="list", emails=[email])
    assert (await shop.ask("GET", "/user/me", token)).status_code == 401
    assert why(await shop.log_in(other)) == "not_allowed"
    # A wrong password doesn't say who is in the list
    assert (await shop.log_in(other, "wrong")).status_code == 401
    assert (await shop.log_in(email)).status_code == 200
    # An account that couldn't be used isn't made
    assert await registration(shop) == "list"
    assert why(await shop.register("new" + email)) == "not_allowed"
    await rule(office)
    assert (await shop.log_in(other)).status_code == 200


async def test_the_last_place_is_of_only_one(office, shop, email):
    await shop.register("first" + email)
    await rule(office, max_accounts=3)
    answers = await asyncio.gather(*(shop.register(f"{n}{email}") for n in range(8)))
    assert sorted(a.status_code for a in answers) == [200] * 2 + [403] * 6
    assert {why(a) for a in answers if a.status_code == 403} == {"accounts_full"}
    assert await registration(shop) == "full"
    assert (await found(office))["accounts"] == 3
    # Fewer than there are takes nobody out
    await rule(office, max_accounts=0)
    assert (await shop.log_in("first" + email)).status_code == 200


async def test_how_many_at_the_same_time(office, shop, email):
    people = [f"{n}{email}" for n in range(5)]
    for one in people:
        await shop.register(one)
    await rule(office, max_online=2)
    answers = await asyncio.gather(*(shop.log_in(one) for one in people))
    assert sorted(a.status_code for a in answers) == [200, 200, 403, 403, 403]
    inside = [p for p, a in zip(people, answers, strict=True) if a.status_code == 200]
    outside = next(p for p in people if p not in inside)
    assert why(await shop.log_in(outside)) == "too_many_people"
    assert (await found(office))["online"] == 2

    # Logging in again is the same person, and leaving gives the place to another
    token = await shop.token(inside[0])
    assert (await found(office))["online"] == 2
    old = answers[people.index(inside[0])].json()["access_token"]
    assert (await shop.ask("POST", "/auth/logout", old)).status_code == 401
    assert (await found(office))["online"] == 2
    assert (await shop.ask("POST", "/auth/logout", token)).status_code == 204
    assert (await shop.log_in(outside)).status_code == 200
    # Fewer than there are now takes nobody out
    await rule(office, max_online=1)
    token = answers[people.index(inside[1])].json()["access_token"]
    assert (await shop.ask("GET", "/user/me", token)).status_code == 200


async def test_who_leaves_the_list_gives_the_place_back(office, shop, email):
    old, invited = "old" + email, "invited" + email
    for one in (old, invited):
        await shop.register(one)
    token = await shop.token(old)
    await rule(office, who_enters="list", emails=[invited], max_online=1)
    assert (await found(office))["online"] == 0
    # Trying to go on with the old login doesn't take it again
    assert (await shop.ask("GET", "/user/me", token)).status_code == 401
    assert (await shop.log_in(invited)).status_code == 200
    # Who stays in the list keeps it
    await rule(office, who_enters="list", emails=[invited, old], max_online=1)
    assert (await found(office))["online"] == 1
    assert why(await shop.log_in(old)) == "too_many_people"


async def test_the_limits_of_an_app_are_not_of_the_others(office, shop, apps, email):
    one, _ = apps
    await rule(office, who_registers="nobody", max_online=1)
    for name in ("a", "b"):
        assert (await one.register(name + email)).status_code == 200
        assert (await one.log_in(name + email)).status_code == 200


@pytest.mark.parametrize(
    ("access", "what"),
    [
        ({"who_registers": "list"}, "emails"),
        ({"who_enters": "list", "emails": [" "]}, "emails"),
        ({"emails": ["not an email"]}, "emails"),
        ({"emails": ["<script>@a.test"]}, "emails"),
        ({"emails": [f"{n}@a.test" for n in range(501)]}, "emails"),
        ({"max_accounts": -1}, "limits"),
        ({"max_online": 0}, "limits"),
        ({"max_online": 10**12}, "limits"),
    ],
)
async def test_wrong_rules_change_nothing(office, shop, access, what):
    before = await found(office)
    body = {**WHAT, "access": access}
    answer = await office.ask("PUT", "/projects/shop", json=body)
    assert answer.status_code == 422
    assert answer.json()["detail"][0]["type"] == what
    assert await found(office) == before


async def test_an_older_backoffice_keeps_the_rules(office, shop):
    await rule(office, who_registers="nobody", max_online=7)
    before = (await found(office))["access"]
    await office.ask("PUT", "/projects/shop", json={**WHAT, "name": "Other"})
    assert (await found(office))["access"] == before
    changes = (await office.ask("GET", "/projects/shop/changes")).json()
    assert [c["what"] for c in changes] == ["details", "access", "details", "methods"][
        :3
    ] + ["methods", "created"]
