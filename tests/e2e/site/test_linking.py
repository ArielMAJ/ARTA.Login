"""Connecting a new login to an account that has no password, or whose is forgotten."""

import asyncio

import pytest
from fastapi_async_sqlalchemy import db
from sqlalchemy import update

from src.database.models.users import User
from src.services.external_service import ExternalService
from src.utils import rate_limits, redis_client
from tests.e2e.entrypoints.test_email_links import PASSWORD
from tests.e2e.site.test_external import set_rules
from tests.e2e.site.test_providers import (
    browser,
    email,
    gmail,
    open_browser,
    outbox,
    pretend,
    servers,
)
from tests.e2e.site.test_site import NEW_PASSWORD

__all__ = ["browser", "email", "gmail", "open_browser", "outbox", "pretend", "servers"]
pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def fresh_limits(monkeypatch, email):
    monkeypatch.setattr(rate_limits.LINK_CODE, "name", f"link-{email}")


def emails_of(outbox, template) -> list[dict]:
    return [one for one in outbox.emails if one["template"] == template]


def why(answer) -> str:
    return answer.json()["detail"][0].get("type")


async def me(server, token) -> dict:
    return (await server.ask("GET", "/user/me", token)).json()


async def logins(server, token) -> dict:
    return (await server.ask("GET", "/auth/external", token)).json()


async def ask_code(server, ticket, outbox) -> str:
    answer = await server.go_on("code", ticket=ticket)
    assert answer.status_code == 204, answer.text
    return emails_of(outbox, "login-code")[-1]["code"]


@pytest.fixture
async def account(servers, browser, gmail):
    """Made with Google, so without a password."""
    return await servers[0].enter(browser, "google", sub="g-1", email=gmail)


async def test_with_the_login_that_already_opens_it(
    servers, browser, gmail, account, outbox
):
    one, _ = servers
    opened = (await one.open(browser, "apple", sub="a-1", email=gmail)).json()
    assert opened["missing"] == "password" and opened["access_token"] is None
    # No password to ask for, as there is none
    assert opened["ways"] == ["google", "email"]
    ticket = opened["ticket"]
    login = await one.code(browser, "google", sub="g-1", email=gmail)
    done = await one.go_on("connect", ticket=ticket, login=login)
    token = done.json()["access_token"]
    assert (await me(one, token))["id"] == account["id"]
    assert (await logins(one, token))["providers"] == ["apple", "google"]
    # Neither the ticket nor the login work again
    login = await one.code(browser, "google", sub="g-1", email=gmail)
    again = await one.go_on("connect", ticket=ticket, login=login)
    assert again.status_code == 400
    straight = (await one.open(browser, "apple", sub="a-1", email=gmail)).json()
    assert straight["access_token"]
    # The owner finds out, in case it was someone else
    [told] = emails_of(outbox, "login-connected")
    assert (told["to"], told["item"]) == (gmail, {"name": "Apple"})


async def test_with_the_login_of_someone_else(servers, browser, gmail, account):
    one, two = servers
    await one.enter(browser, "google", sub="g-2", email=f"eve-{gmail}")
    await two.enter(browser, "google", sub="g-3", email=gmail)
    ticket = (await one.open(browser, "apple", sub="a-1", email=gmail)).json()["ticket"]
    for sub in ("g-2", "g-3", "nobody"):
        login = await one.code(browser, "google", sub=sub, email=gmail)
        refused = await one.go_on("connect", ticket=ticket, login=login)
        assert (refused.status_code, why(refused)) == (403, "another_account")
    # The same Apple account that is waiting proves nothing
    login = await one.code(browser, "apple", sub="a-1", email=gmail)
    assert (await one.go_on("connect", ticket=ticket, login=login)).status_code == 403
    # The ticket is still good for the right one
    login = await one.code(browser, "google", sub="g-1", email=gmail)
    assert (await one.go_on("connect", ticket=ticket, login=login)).status_code == 200


async def test_with_a_code_sent_to_the_email(servers, browser, gmail, account, outbox):
    one, two = servers
    ticket = (await one.open(browser, "apple", sub="a-1", email=gmail)).json()["ticket"]
    code = await ask_code(one, ticket, outbox)
    sent = emails_of(outbox, "login-code")[-1]
    assert sent["to"] == gmail and sent["link"] is None
    # Only with the ticket of who asked for it, and in the same app
    other = (await one.open(browser, "apple", sub="a-1", email=gmail)).json()["ticket"]
    elsewhere = await one.go_on("connect", ticket=other, email_code=code)
    assert (elsewhere.status_code, why(elsewhere)) == (400, "code_over")
    answer = await two.go_on("connect", ticket=ticket, email_code=code)
    assert answer.status_code == 400
    assert (await two.go_on("code", ticket=ticket)).status_code == 400

    written = f" {code[:3]} {code[3:]} "
    done = await one.go_on("connect", ticket=ticket, email_code=written)
    token = done.json()["access_token"]
    assert (await me(one, token))["id"] == account["id"]
    # Google confirmed the email, so it goes on opening the account
    assert (await logins(one, token))["providers"] == ["apple", "google"]
    again = await one.go_on("connect", ticket=ticket, email_code=code)
    assert again.status_code == 400


async def test_guessing_the_code(servers, browser, gmail, account, outbox):
    one, _ = servers
    ticket = (await one.open(browser, "apple", sub="a-1", email=gmail)).json()["ticket"]
    nothing = await one.go_on("connect", ticket=ticket, email_code="123456")
    assert why(nothing) == "code_over", "without asking for one"
    code = await ask_code(one, ticket, outbox)
    wrong = str((int(code) + 1) % 10**6).zfill(6)
    answers = await asyncio.gather(
        *(one.go_on("connect", ticket=ticket, email_code=wrong) for _ in range(12))
    )
    assert sorted(a.status_code for a in answers) == [400] * 7 + [401] * 5
    # Then not even the right one
    late = await one.go_on("connect", ticket=ticket, email_code=code)
    assert why(late) == "code_over"
    # Another one makes the one before stop working
    first = await ask_code(one, ticket, outbox)
    second = await ask_code(one, ticket, outbox)
    if first != second:
        old = await one.go_on("connect", ticket=ticket, email_code=first)
        assert old.status_code == 401
    # And nobody can ask for as many as they want
    for _ in range(2):
        await one.go_on("code", ticket=ticket)
    assert (await one.go_on("code", ticket=ticket)).status_code == 429
    done = await one.go_on("connect", ticket=ticket, email_code=second)
    assert done.status_code in (200, 401)


async def test_the_code_is_not_readable_anywhere(
    servers, browser, gmail, account, outbox, caplog
):
    one, _ = servers
    ticket = (await one.open(browser, "apple", sub="a-1", email=gmail)).json()["ticket"]
    code = await ask_code(one, ticket, outbox)

    def read(redis):
        return [str(redis.hgetall(key)) for key in redis.keys("login:link-code:*")]

    kept = await redis_client.ask(read)
    assert kept and not any(code in one or ticket in one for one in kept)
    assert code not in caplog.text


async def test_an_account_made_to_wait_for_its_owner(
    servers, open_browser, gmail, outbox
):
    """
    Someone signs up with the email of another person, connects a login of their own, and
    waits. When the owner of the email arrives, nothing of that opens the account.
    """
    one, _ = servers
    thief, owner = open_browser(), open_browser()
    await one.register(gmail, PASSWORD)
    old = await one.token(gmail, PASSWORD)
    theirs = {"sub": "thief", "email": f"thief-{gmail}"}
    ticket = (await one.open(thief, "google", token=old, **theirs)).json()["ticket"]
    done = await one.go_on("connect", ticket=ticket, password=PASSWORD)
    old = done.json()["access_token"]

    opened = (await one.open(owner, "apple", sub="owner", email=gmail)).json()
    code = await ask_code(one, opened["ticket"], outbox)
    done = await one.go_on("connect", ticket=opened["ticket"], email_code=code)
    token = done.json()["access_token"]
    assert await logins(one, token) == {"providers": ["apple"], "has_password": False}
    assert (await me(one, token))["is_email_confirmed"]
    assert (await one.ask("GET", "/user/me", old)).status_code == 401
    assert (await one.log_in(gmail, PASSWORD)).status_code != 200
    back = (await one.open(thief, "google", **theirs)).json()
    assert back["access_token"] is None and back["missing"] == "account"


async def test_choosing_a_password_also_takes_out_who_was_waiting(
    servers, browser, gmail, outbox
):
    one, _ = servers
    await one.register(gmail, PASSWORD)
    old = await one.token(gmail, PASSWORD)
    theirs = {"sub": "thief", "email": f"thief-{gmail}"}
    ticket = (await one.open(browser, "google", token=old, **theirs)).json()["ticket"]
    await one.go_on("connect", ticket=ticket, password=PASSWORD)
    await one.ask("POST", "/auth/password-reset", json={"email": gmail})
    link = emails_of(outbox, "reset-password")[-1]["link"]
    body = {"token": link.split("#token=")[1], "password": NEW_PASSWORD}
    done = await one.ask("POST", "/auth/password-reset/confirm", json=body)
    assert done.is_success, done.text
    token = await one.token(gmail, NEW_PASSWORD)
    assert (await logins(one, token))["providers"] == []


async def test_who_is_inside_keeps_the_password(servers, browser, gmail, outbox):
    one, _ = servers
    await one.register(gmail, PASSWORD)
    token = await one.token(gmail, PASSWORD)
    mine = {"sub": "g-9", "email": f"other-{gmail}"}
    opened = (await one.open(browser, "google", token=token, **mine)).json()
    assert opened["ways"] == ["password", "email"]
    code = await ask_code(one, opened["ticket"], outbox)
    done = await one.go_on("connect", ticket=opened["ticket"], email_code=code)
    assert (await me(one, done.json()["access_token"]))["is_email_confirmed"]
    assert (await one.log_in(gmail, PASSWORD)).status_code == 200


async def test_who_only_says_the_email_learns_nothing(servers, browser, email, outbox):
    """Google doesn't answer for this address, so this can be someone else."""
    one, _ = servers
    await one.enter(browser, "apple", sub="a-1", email=email)
    without = (await one.open(browser, "google", sub="g-1", email=email)).json()
    await one.register(f"p{email}", PASSWORD)
    with_one = (await one.open(browser, "google", sub="g-2", email=f"p{email}")).json()
    assert without["ways"] == with_one["ways"] == ["password", "email"]


async def test_only_what_is_on(servers, browser, gmail, account, outbox, monkeypatch):
    one, _ = servers
    await set_rules(one, login_methods=["password", "apple"])
    opened = (await one.open(browser, "apple", sub="a-1", email=gmail)).json()
    assert opened["ways"] == ["email"]
    outbox.status = 503
    failed = await one.go_on("code", ticket=opened["ticket"])
    assert failed.status_code == 503


@pytest.mark.parametrize(
    "proof",
    [
        {},
        {"password": PASSWORD, "email_code": "123456"},
        {"email_code": "1" * 21},
        {"login": {"code": "x"}},
    ],
)
async def test_wrong_proofs(servers, proof):
    answer = await servers[0].go_on("connect", ticket="t" * 43, **proof)
    assert answer.status_code == 422
    assert PASSWORD not in answer.text


async def test_a_blocked_account_is_not_connected(servers, browser, gmail, account):
    one, _ = servers
    ticket = (await one.open(browser, "apple", sub="a-1", email=gmail)).json()["ticket"]
    async with db(commit_on_exit=True):
        await db.session.execute(
            update(User).where(User.id == account["id"]).values(is_blocked=True)
        )
    assert (await one.go_on("code", ticket=ticket)).status_code == 400


async def leave(server, token, provider):
    body = {"provider": provider}
    return await server.ask("POST", "/auth/external/disconnect", token, json=body)


async def test_one_of_many_can_leave_without_a_password(servers, browser, gmail):
    one, _ = servers
    opened = (await one.open(browser, "google", sub="g-1", email=gmail)).json()
    made = await one.go_on("create", ticket=opened["ticket"])
    token = made.json()["access_token"]
    joined = await one.open(browser, "apple", token, sub="a-1", email=gmail)
    token = joined.json()["access_token"]

    # One that the admin turned off doesn't open the account, so it doesn't count
    await set_rules(one, login_methods=["google"])
    assert (await leave(one, token, "google")).status_code == 409
    await set_rules(one, login_methods=["google", "apple"])

    assert (await leave(one, token, "google")).status_code == 204
    kept = await leave(one, token, "apple")
    assert kept.status_code == 409
    assert kept.json()["detail"][0]["type"] == "only_login"
    shown = (await one.ask("GET", "/auth/external", token)).json()
    assert shown == {"providers": ["apple"], "has_password": False}
    again = (await one.open(browser, "apple", sub="a-1", email=gmail)).json()
    assert again["access_token"]


async def test_the_last_two_do_not_leave_together(servers, browser, gmail, monkeypatch):
    one, _ = servers
    read = ExternalService.providers_of

    async def slowly(user):
        found = await read(user)
        await asyncio.sleep(0.3)  # Time for the other request to read the same
        return found

    opened = (await one.open(browser, "google", sub="g-1", email=gmail)).json()
    made = await one.go_on("create", ticket=opened["ticket"])
    token = made.json()["access_token"]
    joined = await one.open(browser, "apple", token, sub="a-1", email=gmail)
    token = joined.json()["access_token"]
    monkeypatch.setattr(ExternalService, "providers_of", staticmethod(slowly))
    answers = await asyncio.gather(
        leave(one, token, "google"), leave(one, token, "apple")
    )
    assert sorted(answer.status_code for answer in answers) == [204, 409]
