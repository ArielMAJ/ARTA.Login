"""The apps, as the backoffice sees and changes them."""

from uuid import uuid4

import pytest
from fastapi_async_sqlalchemy import db

from src.configs.envs import Config
from src.configs.projects import hash_key
from src.database.models.apps import App
from src.database.models.user_types import UserType
from src.database.models.users import User
from src.utils.enums import UserTypeEnum
from tests.e2e.entrypoints.test_apps import Caller, apps, database
from tests.e2e.entrypoints.test_apps import email
from tests.e2e.entrypoints.test_email_links import outbox

__all__ = ["apps", "database", "email", "outbox", "pytestmark"]
pytestmark = pytest.mark.anyio
SITE = "https://shop.test"
WHAT = {
    "name": "Shop",
    "url": SITE,
    "methods": ["password", "arta"],
    "redirects": [f"{SITE}/login/arta"],
    "login_url": f"{SITE}/login/arta",
    "by": "arta:nobody",
}


@pytest.fixture
async def office(client, apps, monkeypatch) -> Caller:
    key = uuid4().hex
    monkeypatch.setattr(Config, "ADMIN_KEYS_SHA256", (hash_key(key),))
    return Caller(client, key)


@pytest.fixture
async def shop(office) -> Caller:
    """A new app, with its own key."""
    given = {"id": "shop", "name": "Shop", "url": SITE, "by": "arta:nobody"}
    made = await office.ask("POST", "/projects", json=given)
    assert made.status_code == 201
    return Caller(office.client, made.json()["key"])


async def found(office: Caller, id: str = "shop") -> dict:
    every = (await office.ask("GET", "/projects")).json()
    return next(one for one in every if one["id"] == id)


async def test_only_the_backoffice_gets_in(client, apps, office, monkeypatch):
    one, _ = apps
    ways = [
        ("GET", "/projects"),
        ("POST", "/projects"),
        ("PUT", f"/projects/{one.slug}"),
        ("PUT", f"/projects/{one.slug}/active"),
        ("GET", f"/projects/{one.slug}/changes"),
        ("POST", f"/projects/{one.slug}/accounts/search"),
        ("POST", f"/projects/{one.slug}/keys"),
        ("POST", f"/projects/{one.slug}/keys/1/revoke"),
    ]
    for method, path in ways:
        for caller in (Caller(client), Caller(client, "wrong"), one):
            assert (await caller.ask(method, path, json={})).status_code == 403
    # It isn't an app, so it doesn't log anyone in
    assert (await office.log_in("ana@example.com")).status_code == 403
    monkeypatch.setattr(Config, "ADMIN_KEYS_SHA256", ())
    assert (await office.ask("GET", "/projects")).status_code == 403
    assert (await Caller(client).ask("GET", "/projects")).status_code == 403


async def test_an_app_from_the_beginning(office, shop, email):
    assert (await shop.register(email)).status_code == 200
    app = await found(office)
    assert app["methods"] == ["password"] and app["redirects"] == []
    assert app["ready"] == ["password", "arta"] and len(app["keys"]) == 1
    assert (await office.ask("PUT", "/projects/shop", json=WHAT)).status_code == 204
    app = await found(office)
    assert {k: app[k] for k in WHAT if k != "by"} == {
        k: v for k, v in WHAT.items() if k != "by"
    }
    again = {"id": "shop", "name": "Shop", "url": SITE, "by": "x"}
    assert (await office.ask("POST", "/projects", json=again)).status_code == 409


@pytest.mark.parametrize(
    ("wrong", "what"),
    [
        ({"name": " "}, "name"),
        ({"url": "http://shop.test"}, "url"),
        ({"methods": []}, "methods"),
        ({"methods": ["google"]}, "methods"),
        ({"redirects": []}, "redirects"),
        ({"redirects": ["javascript:alert(1)"]}, "redirects"),
        ({"login_url": "https://evil.test/"}, "login_url"),
    ],
)
async def test_what_is_wrong_changes_nothing(office, shop, wrong, what):
    before = await found(office)
    answer = await office.ask("PUT", "/projects/shop", json={**WHAT, **wrong})
    assert answer.status_code == 422
    assert answer.json()["detail"][0]["type"] == what
    assert await found(office) == before
    assert len((await office.ask("GET", "/projects/shop/changes")).json()) == 1


async def test_google_and_apple_are_ready_when_they_have_their_ids(
    office, shop, monkeypatch
):
    google = {**WHAT, "methods": ["password", "google"]}
    refused = await office.ask("PUT", "/projects/shop", json=google)
    assert refused.status_code == 422
    # The API only has the ids. The secrets are in the site
    monkeypatch.setattr(Config.PROVIDERS, "GOOGLE_CLIENT_ID", "id", raising=False)
    assert (await found(office))["ready"] == ["password", "arta", "google"]
    nowhere = await office.ask(
        "PUT", "/projects/shop", json={**google, "redirects": []}
    )
    assert nowhere.json()["detail"][0]["type"] == "redirects"
    done = await office.ask("PUT", "/projects/shop", json=google)
    assert done.status_code == 204
    assert (await found(office))["methods"] == ["password", "google"]


async def test_an_app_that_is_off_and_its_keys(office, shop, apps, email):
    one, _ = apps
    turn = {"by": "x", "is_active": False}
    assert (
        await office.ask("PUT", "/projects/shop/active", json=turn)
    ).status_code == 204
    assert (await shop.register(email)).status_code == 403
    await office.ask("PUT", "/projects/shop/active", json={**turn, "is_active": True})
    assert (await shop.register(email)).status_code == 200

    [first] = (await found(office))["keys"]
    revoke = f"/projects/shop/keys/{first['id']}/revoke"
    last = await office.ask("POST", revoke, json={"by": "x"})
    assert last.status_code == 409 and last.json()["detail"][0]["type"] == "last_key"
    made = await office.ask("POST", "/projects/shop/keys", json={"by": "x"})
    second = Caller(office.client, made.json()["key"])
    other = f"/projects/{one.slug}/keys/{first['id']}/revoke"
    assert (await office.ask("POST", other, json={"by": "x"})).status_code == 404
    assert (await office.ask("POST", revoke, json={"by": "x"})).status_code == 204
    assert (await shop.log_in(email)).status_code == 403
    assert (await second.log_in(email)).status_code == 200


async def test_the_history_says_who(office, shop, apps, email):
    one, _ = apps
    async with db(commit_on_exit=True):
        kind = await UserType.get_by_title(UserTypeEnum.USER)
        ada = await User.new(
            user_type_id=kind.id,
            name="Ada Admin",
            email=email,
            password="none",
            is_email_confirmed=True,
        )
        ada_id = str(ada.public_id)
    # An account of an app with someone's id doesn't write in their name
    await one.register("one" + email)
    async with db():
        app = await App.get(slug=one.slug)
        theirs = await User.get_by_email("one" + email, app.id)
        their_id = str(theirs.public_id)
    for by in (f"arta:{ada_id}", f"arta:{their_id}", "arta:x"):
        await office.ask(
            "PUT", "/projects/shop", json={**WHAT, "name": f"S {by[5:9]}", "by": by}
        )
    changes = (await office.ask("GET", "/projects/shop/changes")).json()
    assert [(c["what"], c["by"]) for c in changes] == [
        ("details", ""),
        ("details", ""),
        ("details", "Ada Admin"),
        ("methods", "Ada Admin"),
        ("created", ""),
    ]
    async with db(commit_on_exit=True):
        await (await User.get_by_id(ada.id)).delete()


async def test_the_emails_are_of_the_app(shop, email, outbox):
    """ARTA.Notifications knows only this service, and not each app."""
    assert (await shop.register(email)).status_code == 200
    [sent] = outbox.emails
    assert sent["app"] == {"name": "Shop", "url": SITE}
    assert sent["link"].startswith(f"{SITE}/")


async def test_whose_the_ids_are(office, shop, apps, email):
    async def find(app="shop", **what):
        path = f"/projects/{app}/accounts/search"
        return await office.ask("POST", path, json=what)

    mine = (await shop.register(email)).json()["id"]
    other, _ = apps
    await other.register(email)
    account = {"id": mine, "name": "Ana Dias", "email": email}
    found = (await find(ids=[mine])).json()
    assert [(one["id"], one["email"]) for one in found] == [(mine, email)]
    assert set(found[0]) == set(account)
    # A part of the email, in any capitals
    assert (await find(email=email[2:].upper())).json() == found
    # The same id and the same email in another app are of someone else
    of_other = (await find(other.slug, email=email)).json()
    assert [one["id"] for one in of_other] != [mine]
    assert (await find(other.slug, ids=[mine])).json() == []
    # Nothing is not everyone, and neither is what a search can mean by itself
    for what in ({}, {"email": " "}, {"email": "%"}, {"email": "_____"}):
        assert (await find(**what)).json() == []
    assert (await find("nobody", ids=[mine])).status_code == 404
    for wrong in ({"ids": [0]}, {"ids": [1] * 101}, {"email": "\x00"}, {"x": 1}):
        assert (await find(**wrong)).status_code == 422
