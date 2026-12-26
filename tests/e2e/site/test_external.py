"""Opening the account of an app with the ARTA account."""

import asyncio
from uuid import uuid4

import pytest
from fastapi_async_sqlalchemy import db
from sqlalchemy import delete, select, update

from src.configs.envs import Config
from src.database.models.apps import App
from src.database.models.identities import Identity
from src.database.models.users import User
from src.services.app_service import AppService
from src.utils import rate_limits
from tests.e2e.entrypoints.test_apps import Caller
from tests.e2e.site.test_openid import BACK, PHONE, Client, agree, confirm_email
from tests.e2e.site.test_site import (
    NEW_PASSWORD,
    PASSWORD,
    browser,
    email,
    open_browser,
    outbox,
    sign_up,
)

__all__ = ["browser", "email", "open_browser", "outbox", "pytestmark"]
pytestmark = pytest.mark.anyio


class Server(Caller):
    """Of an app whose accounts are here."""

    def __init__(self, client, app, key):
        super().__init__(client, key)
        self.site = Client(app, key)

    async def code(self, person, **changes) -> dict:
        code = (await agree(person, self.site, prompt="consent", **changes))["code"]
        return {
            "code": code,
            "code_verifier": self.site.verifier,
            "redirect_uri": changes.get("redirect_uri", BACK),
        }

    async def open(self, person, token=None, **changes):
        body = await self.code(person, **changes)
        return await self.ask("POST", "/auth/external/open", token, json=body)

    async def go_on(self, what, **body):
        return await self.ask("POST", f"/auth/external/{what}", json=body)

    async def me(self, token):
        return (await self.ask("GET", "/user/me", token)).json()


@pytest.fixture
async def servers(open_browser, client):
    made = []
    try:
        async with db(commit_on_exit=True):
            for name in ("one", "two"):
                app, key = await AppService.register(
                    f"{name}-{uuid4().hex[:8]}",
                    name.title(),
                    "https://one.test",
                    ["password", "arta"],
                )
                await AppService.set_redirects(app, [BACK, PHONE])
                made.append(Server(client, app, key))
        yield made
    finally:
        async with db(commit_on_exit=True):
            await db.session.execute(delete(User).where(User.app_id.is_not(None)))
            await db.session.execute(delete(App))


@pytest.fixture
async def person(browser, email):
    await sign_up(browser, email)
    await confirm_email(email)
    return browser


async def test_someone_new(servers, person, email):
    one, two = servers
    first = (await one.open(person)).json()
    assert (first["missing"], first["email"]) == ("account", email)
    assert first["access_token"] is None
    made = (await one.go_on("create", ticket=first["ticket"])).json()
    me = await one.me(made["access_token"])
    assert (me["email"], me["is_email_confirmed"]) == (email, True)
    # The ticket is over, and the next time nothing is missing
    assert (await one.go_on("create", ticket=first["ticket"])).status_code == 400
    again = (await one.open(person, redirect_uri=PHONE)).json()
    assert (await one.me(again["access_token"]))["id"] == me["id"]
    # In another app it is another account
    elsewhere = await two.open(person)
    assert elsewhere.json()["missing"] == "account"
    # Without a password, none is right
    for password in ("none", "", PASSWORD):
        assert (await one.log_in(email, password)).status_code != 200


async def test_who_already_had_an_account_shows_that_it_is_theirs(
    servers, person, email
):
    one, _ = servers
    account = (await one.register(email, NEW_PASSWORD)).json()["id"]
    opened = (await one.open(person)).json()
    assert opened["missing"] == "password" and opened["access_token"] is None
    ticket = opened["ticket"]
    assert (await one.go_on("create", ticket=ticket)).status_code == 400
    ticket = (await one.open(person)).json()["ticket"]
    # The password of the ARTA account is another one
    wrong = await one.go_on("connect", ticket=ticket, password=PASSWORD)
    assert wrong.status_code == 401
    right = await one.go_on("connect", ticket=ticket, password=NEW_PASSWORD)
    assert (await one.me(right.json()["access_token"]))["id"] == account
    again = await one.go_on("connect", ticket=ticket, password=NEW_PASSWORD)
    assert again.status_code == 400
    # From now on, straight in, and the password still works
    token = (await one.open(person)).json()["access_token"]
    assert (await one.me(token))["id"] == account
    assert (await one.log_in(email, NEW_PASSWORD)).status_code == 200


async def test_guessing_the_password_there_counts_as_logging_in(
    servers, person, email, monkeypatch
):
    one, _ = servers
    monkeypatch.setattr(rate_limits.LOGIN, "times", 3)
    await one.register(email, NEW_PASSWORD)
    ticket = (await one.open(person)).json()["ticket"]
    tries = [
        await one.go_on("connect", ticket=ticket, password=f"wrong-{n}")
        for n in range(4)
    ]
    assert [answer.status_code for answer in tries] == [401, 401, 401, 429]
    assert (await one.log_in(email, NEW_PASSWORD)).status_code == 429


async def test_connecting_from_inside(servers, person, email):
    one, _ = servers
    other_email = f"other-{email}"
    account = (await one.register(other_email, NEW_PASSWORD)).json()["id"]
    token = await one.token(other_email, NEW_PASSWORD)
    shown = await one.ask("GET", "/auth/external", token)
    assert shown.json() == {"providers": [], "has_password": True}
    # A stolen login isn't enough to leave another door open
    opened = (await one.open(person, token)).json()
    assert (opened["missing"], opened["email"]) == ("password", other_email)
    done = await one.go_on("connect", ticket=opened["ticket"], password=NEW_PASSWORD)
    token = done.json()["access_token"]
    shown = await one.ask("GET", "/auth/external", token)
    assert shown.json()["providers"] == ["arta"]
    again = (await one.open(person)).json()
    me = await one.me(again["access_token"])
    assert me["id"] == account

    # The same ARTA account doesn't open two accounts of the same app
    await one.register(email, NEW_PASSWORD)
    second = await one.token(email, NEW_PASSWORD)
    refused = await one.open(person, second)
    assert refused.status_code == 409

    token = await one.token(other_email, NEW_PASSWORD)
    body = {"provider": "arta"}
    gone = await one.ask("POST", "/auth/external/disconnect", token, json=body)
    assert gone.status_code == 204
    again = await one.open(person)
    assert again.json()["missing"] == "password"


async def test_the_only_way_in_stays(servers, person, email):
    one, _ = servers
    ticket = (await one.open(person)).json()["ticket"]
    token = (await one.go_on("create", ticket=ticket)).json()["access_token"]
    body = {"provider": "arta"}
    kept = await one.ask("POST", "/auth/external/disconnect", token, json=body)
    assert kept.status_code == 409
    assert kept.json()["detail"][0]["type"] == "only_login"
    shown = await one.ask("GET", "/auth/external", token)
    assert shown.json() == {"providers": ["arta"], "has_password": False}


async def test_what_is_of_another_app(servers, person):
    one, two = servers
    body = await one.code(person)
    assert (await two.ask("POST", "/auth/external/open", json=body)).status_code == 400
    ticket = (await one.open(person)).json()["ticket"]
    assert (await two.go_on("create", ticket=ticket)).status_code == 400
    assert (await one.go_on("create", ticket=ticket)).status_code == 200


async def test_wrong_codes(servers, person):
    one, _ = servers
    right = await one.code(person)
    for wrong in (
        {"code": "x" * 43},
        {"code_verifier": "y" * 43},
        {"redirect_uri": "https://evil.test"},
    ):
        body = {**await one.code(person), **wrong}
        answer = await one.ask("POST", "/auth/external/open", json=body)
        assert answer.status_code == 400, wrong
    many = await asyncio.gather(
        *(one.ask("POST", "/auth/external/open", json=right) for _ in range(5))
    )
    assert sorted(answer.status_code for answer in many) == [200] + [400] * 4


async def test_many_at_the_same_time_make_one_account(servers, person, email):
    one, _ = servers
    tickets = [(await one.open(person)).json()["ticket"] for _ in range(4)]
    answers = await asyncio.gather(*(one.go_on("create", ticket=t) for t in tickets))
    assert sorted(answer.status_code for answer in answers) == [200, 400, 400, 400]
    async with db():
        found = await db.session.scalars(
            select(User.id).where(User.email == email, User.app_id.is_not(None))
        )
        assert len(found.all()) == 1
        assert len(await Identity.get_all()) == 1


async def test_blocked_and_turned_off(servers, person, email):
    one, _ = servers
    ticket = (await one.open(person)).json()["ticket"]
    account = await one.me(
        (await one.go_on("create", ticket=ticket)).json()["access_token"]
    )
    async with db(commit_on_exit=True):
        await db.session.execute(
            update(User).where(User.id == account["id"]).values(is_blocked=True)
        )
    refused = await one.open(person)
    assert refused.status_code == 401
    body = await one.code(person)
    async with db(commit_on_exit=True):
        await AppService.set_methods(one.site.slug, ["password"])
    answer = await one.ask("POST", "/auth/external/open", json=body)
    assert answer.status_code == 403


async def test_without_an_app(client, person):
    body = {
        "code": "x" * 43,
        "code_verifier": "y" * 43,
        "redirect_uri": BACK,
    }
    assert (await client.post("/auth/external/open", json=body)).status_code == 403


async def test_where_the_app_sends_the_person(servers, client, monkeypatch):
    one, _ = servers
    assert "arta" not in (await one.ask("GET", "/auth/methods")).json()
    monkeypatch.setattr(Config, "ARTA_SITE_URL", "https://site.test")
    assert (await one.ask("GET", "/auth/methods")).json()["arta"] == {
        "authorize_url": "https://site.test/oauth/authorize",
        "client_id": one.site.slug,
    }
    async with db(commit_on_exit=True):
        await AppService.set_methods(one.site.slug, ["password"])
    assert "arta" not in (await one.ask("GET", "/auth/methods")).json()


async def set_rules(server: Server, **rules) -> None:
    async with db(commit_on_exit=True):
        app = await App.get_by_id(server.site.id)
        await app.update(**rules)


async def test_the_rules_hold_with_the_arta_account_too(servers, person, email):
    one, two = servers
    await set_rules(one, who_registers="nobody")
    refused = await one.open(person)
    assert refused.status_code == 403
    assert refused.json()["detail"][0]["type"] == "registration_closed"
    # The rule can change between the two steps
    await set_rules(one, who_registers="everyone")
    ticket = (await one.open(person)).json()["ticket"]
    await set_rules(one, max_accounts=0)
    full = await one.go_on("create", ticket=ticket)
    assert full.json()["detail"][0]["type"] == "accounts_full"
    # Connecting isn't a new account
    await set_rules(one, max_accounts=None)
    await one.register(email, NEW_PASSWORD)
    await set_rules(one, who_registers="nobody")
    ticket = (await one.open(person)).json()["ticket"]
    done = await one.go_on("connect", ticket=ticket, password=NEW_PASSWORD)
    assert done.status_code == 200
    back = await one.open(person)
    assert back.json()["access_token"]
    await set_rules(one, who_enters="list", allowed_emails=["other@example.com"])
    out = await one.open(person)
    assert out.json()["detail"][0]["type"] == "not_allowed"
    elsewhere = await two.open(person)
    assert elsewhere.json()["missing"] == "account"


async def test_an_app_without_accounts_here(servers, person, email):
    """The page of ARTA says it, as the app would only hear that the login failed."""
    one, _ = servers
    await set_rules(one, login_methods=["arta"], who_registers="nobody")
    page = await one.site.ask(person)
    assert page.status_code == 403 and "currently unavailable" in page.text
    silent = await one.site.ask(person, prompt="none")
    assert "error=" in silent.headers["location"]
    await set_rules(one, who_registers="list", allowed_emails=[email])
    await agree(person, one.site)
    # Who already uses it isn't new
    await set_rules(one, who_registers="nobody")
    assert "code=" in (await one.site.ask(person)).headers["location"]
    await set_rules(one, who_enters="list", allowed_emails=["other@example.com"])
    assert "not authorized to access" in (await one.site.ask(person)).text
