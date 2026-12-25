"""Apps with accounts of their own, that can't reach the ones of the others."""

import asyncio
import json
from uuid import uuid4

import pytest
from fastapi_async_sqlalchemy import db
from sqlalchemy import delete, select, update

from src.configs.projects import hash_key
from src.database.models.apps import App
from src.database.models.user_types import UserType
from src.database.models.users import User
from src.manage_apps import read_arguments, run
from src.services.app_service import AppService
from src.utils.enums import UserTypeEnum
from tests.e2e.entrypoints.test_email_links import PASSWORD, outbox

__all__ = ["outbox", "pytestmark"]
pytestmark = pytest.mark.anyio
NEW_PASSWORD = "another-Pass-77"


class Caller:
    """The server of an app."""

    def __init__(self, client, key: str = ""):
        self.client, self.key = client, {"API-KEY": key} if key else {}

    async def ask(self, method, path, token=None, **more):
        login = {"Authorization": f"Bearer {token}"} if token else {}
        return await self.client.request(
            method, path, headers={**self.key, **login}, **more
        )

    async def register(self, email, password=PASSWORD):
        body = {"name": "Ana Souza", "email": email, "password": password}
        return await self.ask("POST", "/user/register", json=body)

    async def log_in(self, email, password=PASSWORD):
        form = {"username": email, "password": password}
        return await self.ask("POST", "/auth/token", data=form)

    async def token(self, email, password=PASSWORD):
        return (await self.log_in(email, password)).json()["access_token"]


@pytest.fixture(autouse=True)
async def database(client):
    """The application connects to it in the first request."""
    await client.get("/health")


@pytest.fixture
async def apps(client, database):
    """Two of them, and nothing left after, as with any app the others need a key."""
    made = {}
    try:
        async with db(commit_on_exit=True):
            for name in ("one", "two"):
                app, key = await AppService.register(
                    f"{name}-{uuid4().hex[:8]}", name, "https://a.test", ["password"]
                )
                made[name] = Caller(client, key)
                made[name].slug = app.slug
        yield made["one"], made["two"]
    finally:
        async with db(commit_on_exit=True):
            await db.session.execute(delete(User).where(User.app_id.is_not(None)))
            await db.session.execute(delete(App))


@pytest.fixture
def email():
    return f"{uuid4().hex}@example.com"


async def make_admin(user_id: int) -> None:
    async with db(commit_on_exit=True):
        kind = await UserType.get_by_title(UserTypeEnum.SUPER_ADMIN)
        await db.session.execute(
            update(User).where(User.id == user_id).values(user_type_id=kind.id)
        )


async def test_the_same_email_has_an_account_in_each(apps, email):
    one, two = apps
    first = (await one.register(email)).json()["id"]
    assert (await two.log_in(email)).status_code == 401
    second = (await two.register(email, NEW_PASSWORD)).json()["id"]
    assert first != second
    assert (await one.register(email)).status_code == 400
    # Each has its password
    assert (await one.log_in(email, NEW_PASSWORD)).status_code == 401
    assert (await two.log_in(email, PASSWORD)).status_code == 401
    me = await one.ask("GET", "/user/me", await one.token(email))
    assert me.json()["id"] == first


async def test_a_login_only_opens_its_app(apps, email):
    one, two = apps
    for app in apps:
        await app.register(email)
    token = await one.token(email)
    assert (await two.ask("GET", "/user/me", token)).status_code == 401
    assert (await one.ask("GET", "/user/me", token)).status_code == 200


async def test_an_admin_of_one_app_does_not_reach_the_other(apps, email):
    one, two = apps
    admin = (await one.register(email)).json()["id"]
    await make_admin(admin)
    other = (await two.register(email)).json()["id"]
    token = await one.token(email)
    seen = await one.ask("GET", "/user/", token)
    assert [user["id"] for user in seen.json()] == [admin]
    path = f"/user/{other}"
    change = {"name": "Eve Souza", "email": email, "password": NEW_PASSWORD}
    for answer in (
        await one.ask("GET", path, token),
        await one.ask("PUT", path, token, json=change),
        await one.ask("DELETE", path, token),
    ):
        assert answer.status_code == 404
    assert (await two.log_in(email)).status_code == 200


async def test_the_links_only_work_in_their_app(apps, outbox, email):
    one, two = apps
    for app in apps:
        await app.register(email)
    outbox.emails.clear()
    await one.ask("POST", "/auth/password-reset", json={"email": email})
    page, token = outbox.emails[-1]["link"].split("#token=")
    assert page == "https://a.test/reset-password"
    new = {"token": token, "password": NEW_PASSWORD}
    used = await two.ask("POST", "/auth/password-reset/confirm", json=new)
    assert used.status_code == 400
    # And trying it there didn't spend it
    used = await one.ask("POST", "/auth/password-reset/confirm", json=new)
    assert used.status_code == 204
    assert (await one.log_in(email, NEW_PASSWORD)).status_code == 200
    assert (await two.log_in(email, PASSWORD)).status_code == 200


async def test_the_languages_of_another_app_are_not_known(apps, email):
    one, two = apps
    body = {"name": "Ana Souza", "email": email, "password": PASSWORD}
    headers = {**one.key, "Accept-Language": "es"}
    await one.client.post("/user/register", json=body, headers=headers)
    other = f"{uuid4().hex}@example.com"
    await two.register(other)
    asked = {"emails": [email]}
    token = await two.token(other)
    answer = await two.ask("POST", "/user/languages", token, json=asked)
    assert answer.json()["languages"] == {email: None}


async def test_with_apps_nobody_enters_without_a_key(client, apps, email):
    one, _ = apps
    for stranger in (Caller(client), Caller(client, "login_wrong")):
        assert (await stranger.register(email)).status_code == 403
    async with db(commit_on_exit=True):
        await db.session.execute(update(App).values(is_active=False))
    # An app that is off has no logins, and doesn't open the door to who has no key
    assert (await one.register(email)).status_code == 403
    assert (await Caller(client).register(email)).status_code == 403


async def test_a_type_of_login_can_be_turned_off(apps, email):
    one, two = apps
    await one.register(email)
    async with db(commit_on_exit=True):
        await AppService.set_methods(one.slug, ["google", "arta"])
    methods = await one.ask("GET", "/auth/methods")
    assert methods.json() == {"methods": ["arta", "google"]}
    reset = {"token": "x", "password": NEW_PASSWORD}
    for answer in (
        await one.log_in(email),
        await one.register(f"x{email}"),
        await one.ask("POST", "/auth/password-reset", json={"email": email}),
        await one.ask("POST", "/auth/password-reset/confirm", json=reset),
    ):
        assert answer.status_code == 403
        assert answer.json()["detail"][0]["type"] == "method"
    assert (await two.register(email)).status_code == 200


async def test_two_sign_ups_at_the_same_time_make_one_account(apps, email):
    one, _ = apps
    answers = await asyncio.gather(
        *(one.register(email) for _ in range(5)), return_exceptions=True
    )
    created = [a for a in answers if getattr(a, "status_code", 0) == 200]
    async with db():
        found = await db.session.scalars(select(User.id).where(User.email == email))
        assert len(found.all()) == len(created) == 1


async def test_the_command_registers_changes_and_adds_keys(client, email):
    before = Caller(client)
    account = (await before.register(email)).json()["id"]
    try:
        add = ["add", "first", "First", "https://first.test/", "password"]
        lines = await run(read_arguments([*add, "--take-accounts"]))
        app = Caller(client, lines[0].split(": ")[1])
        # The account from before is the same, with the same number
        me = await app.ask("GET", "/user/me", await app.token(email))
        assert me.json()["id"] == account
        lines = await run(read_arguments(["new-key", "first"]))
        for key in (app, Caller(client, lines[0].split(": ")[1])):
            assert (await key.log_in(email)).status_code == 200
        await run(read_arguments(["methods", "first", "apple", "password"]))
        assert await run(read_arguments(["list"])) == [
            "first  https://first.test  password, apple"
        ]
        # The second can't take them from the first
        with pytest.raises(ValueError, match="Only the first"):
            add = ["add", "other", "Other", "https://b.test", "password"]
            await run(read_arguments([*add, "--take-accounts"]))
        assert len(await run(read_arguments(["list"]))) == 1
    finally:
        async with db(commit_on_exit=True):
            await db.session.execute(update(User).values(app_id=None))
            await db.session.execute(delete(App))


@pytest.mark.parametrize(
    "changes",
    [
        {"slug": "With spaces"},
        {"slug": "default"},
        {"name": " "},
        {"app_url": "http://app.test"},
        {"app_url": "https://app.test/path"},
        {"app_url": "https://user@app.test"},
        {"app_url": "javascript:alert(1)"},
        {"methods": []},
        {"methods": ["facebook"]},
    ],
)
async def test_wrong_apps_are_not_registered(client, changes):
    right = {"slug": "app", "name": "App", "app_url": "https://app.test"}
    async with db(commit_on_exit=True):
        with pytest.raises(ValueError):
            await AppService.register(**{**right, "methods": ["password"], **changes})
        assert not await App.get_all()


async def test_the_first_app_comes_from_the_settings(client, email):
    before = Caller(client)
    account = (await before.register(email)).json()["id"]
    old_token = await before.token(email)
    key = "login_" + uuid4().hex
    app = {
        "slug": "first",
        "name": "First",
        "app_url": "https://first.test",
        "login_methods": ["password"],
        "key_sha256": hash_key(key),
    }
    try:
        # What is wrong changes nothing, and people can still log in
        for wrong in ("{", "{}", json.dumps({**app, "key_sha256": key})):
            await AppService.register_first(wrong)
        await AppService.register_first(json.dumps({**app, "app_url": "http://a.test"}))
        assert (await before.log_in(email)).status_code == 200
        async with db():
            assert not await App.get_all()

        # Many instances can start together, and later ones do nothing
        settings = json.dumps(app)
        await asyncio.gather(*(AppService.register_first(settings) for _ in range(4)))
        await AppService.register_first(json.dumps({**app, "slug": "second"}))
        async with db():
            assert [found.slug for found in await App.get_all()] == ["first"]
        caller = Caller(client, key)
        me = await caller.ask("GET", "/user/me", await caller.token(email))
        assert me.json()["id"] == account
        assert (await before.log_in(email)).status_code == 403
        assert (await caller.ask("GET", "/user/me", old_token)).status_code == 401
    finally:
        async with db(commit_on_exit=True):
            await db.session.execute(update(User).values(app_id=None))
            await db.session.execute(delete(App))
