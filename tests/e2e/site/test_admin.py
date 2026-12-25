"""Deleting the account, and the panel of the apps, which only some people reach."""

import re
from uuid import uuid4

import pytest
from fastapi_async_sqlalchemy import db
from sqlalchemy import delete, select

from src.configs.envs import Config
from src.configs.projects import hash_key
from src.database.models.app_changes import AppChange
from src.database.models.apps import App, AppKey
from src.database.models.openid import Consent
from src.database.models.users import User
from src.services import session_service
from src.services.app_service import AppService
from src.utils import redis_client
from tests.e2e.site.test_openid import confirm_email
from tests.e2e.site.test_site import (
    PASSWORD,
    browser,
    email,
    is_in,
    log_in,
    open_browser,
    outbox,
    sign_up,
)

__all__ = ["browser", "email", "open_browser", "outbox", "pytestmark"]
pytestmark = pytest.mark.anyio


async def test_the_page_about_privacy(open_browser, monkeypatch):
    monkeypatch.setattr(Config, "SITE_CONTACT", "privacy@example.com")
    for language, title in (("en", "Your rights"), ("pt", "Seus direitos")):
        page = (await open_browser(language=language).get("/privacy")).text
        assert title in page and "mailto:privacy@example.com" in page
    assert "/privacy" in (await open_browser().get("/signup")).text


async def test_deleting_the_account(browser, open_browser, email):
    assert "Log in first" in (await browser.get("/delete-account")).text
    form = {"password": PASSWORD}
    there = (await browser.post("/delete-account", data=form)).headers["location"]
    assert there == "/login"
    await sign_up(browser, email)
    phone = open_browser()
    await log_in(phone, email)
    wrong = await browser.post("/delete-account", data={"password": "wrong"})
    assert wrong.status_code == 401 and await is_in(browser)
    evil = open_browser(origin="https://evil.test")
    evil.cookies.update(dict(browser.cookies))
    assert (await evil.post("/delete-account", data=form)).status_code == 403

    done = await browser.post("/delete-account", data=form)
    assert "Your account was deleted" in done.text
    assert not await is_in(browser) and not await is_in(phone)
    assert (await log_in(browser, email)).status_code == 401
    async with db():
        found = await db.session.scalar(select(User.id).where(User.email == email))
        assert found is None
    # The same email can begin again, with nothing from before
    assert (await sign_up(browser, email)).is_redirect


@pytest.fixture
async def apps(open_browser):
    try:
        async with db(commit_on_exit=True):
            app, _ = await AppService.register(
                f"one-{uuid4().hex[:8]}", "One", "https://one.test", ["password"]
            )
        yield app.slug
    finally:
        async with db(commit_on_exit=True):
            await db.session.execute(delete(App))


@pytest.fixture
async def admin(browser, email, monkeypatch):
    monkeypatch.setattr(Config, "SITE_ADMINS", frozenset({email}))
    await sign_up(browser, email)
    await confirm_email(email)
    await browser.post("/admin/unlock", data={"password": PASSWORD})
    return browser


async def app_of(slug: str) -> App:
    async with db():
        return await App.get(slug=slug)


async def test_nobody_else_knows_that_there_is_a_panel(
    apps, browser, open_browser, email, monkeypatch
):
    paths = ["/admin", "/admin/unlock", f"/admin/apps/{apps}"]
    actions = ["/admin/unlock", "/admin/apps"] + [
        f"/admin/apps/{apps}/{what}"
        for what in ("methods", "details", "active", "keys", "keys/1/remove")
    ]

    async def is_hidden(who):
        for path in paths:
            page = await who.get(path)
            assert page.status_code == 404 and "one.test" not in page.text
        for path in actions:
            answer = await who.post(path, data={"password": PASSWORD, "on": "no"})
            assert answer.status_code == 404

    await is_hidden(open_browser())
    await sign_up(browser, email)
    await is_hidden(browser)
    # In the list, but whoever has the account never showed that the email is theirs
    monkeypatch.setattr(Config, "SITE_ADMINS", frozenset({email}))
    await is_hidden(browser)
    assert "/admin" not in (await browser.get("/")).text
    assert (await app_of(apps)).is_active


async def test_the_panel_asks_for_the_password(apps, browser, email, monkeypatch):
    monkeypatch.setattr(Config, "SITE_ADMINS", frozenset({email}))
    await sign_up(browser, email)
    await confirm_email(email)
    assert 'href="/admin"' in (await browser.get("/")).text
    assert (await browser.get("/admin")).headers["location"] == "/admin/unlock"
    refused = await browser.post(f"/admin/apps/{apps}/active", data={"on": "no"})
    assert refused.headers["location"] == "/admin/unlock"
    assert (await app_of(apps)).is_active
    wrong = await browser.post("/admin/unlock", data={"password": "wrong"})
    assert wrong.status_code == 401
    assert (await browser.get("/admin")).is_redirect
    monkeypatch.setattr(session_service, "UNLOCKED_SECONDS", 100)
    await browser.post("/admin/unlock", data={"password": PASSWORD})
    assert "One" in (await browser.get("/admin")).text
    for key in redis_client.client().keys("login:unlocked:*"):
        redis_client.client().delete(key)
    assert (await browser.get("/admin")).is_redirect
    for _ in range(12):
        last = await browser.post("/admin/unlock", data={"password": "wrong"})
    assert last.status_code == 429


async def test_an_app_from_the_beginning(apps, admin, client):
    slug = f"new-{uuid4().hex[:8]}"
    form = {"slug": slug, "name": "New <b>app</b>", "url": "https://new.test"}
    wrong = await admin.post("/admin/apps", data=form)
    assert wrong.status_code == 422 and "<b>app" not in wrong.text
    made = await admin.post("/admin/apps", data={**form, "name": "New"})
    key = re.search(r"login_[\w-]{40,}", made.text)[0]
    asked = await client.get("/auth/methods", headers={"API-KEY": key})
    assert asked.json() == {"methods": ["password"]}
    # Only once, and never in the history
    page = (await admin.get(f"/admin/apps/{slug}")).text
    assert key not in page and hash_key(key) not in page
    async with db():
        changes = await AppChange.get_all()
        assert not any(key in change.detail for change in changes)
    again = await admin.post("/admin/apps", data={**form, "name": "New"})
    assert "already an app" in again.text


async def test_the_first_app_is_not_made_here(admin):
    form = {"slug": "first", "name": "First", "url": "https://first.test"}
    assert "with the command" in (await admin.post("/admin/apps", data=form)).text
    async with db():
        assert not await App.get_all()


async def test_types_of_login(apps, admin):
    path = f"/admin/apps/{apps}/methods"
    assert (await admin.post(path, data={"methods": ["arta"]})).is_redirect
    assert (await app_of(apps)).login_methods == ["arta"]
    assert "nowhere to go back" in (await admin.get(f"/admin/apps/{apps}")).text
    for wrong in ([], ["google"], ["password", "facebook"]):
        assert (await admin.post(path, data={"methods": wrong})).status_code == 422
    assert (await app_of(apps)).login_methods == ["arta"]


async def test_details_change_all_or_nothing(apps, admin):
    path = f"/admin/apps/{apps}/details"
    right = {
        "name": "Uno",
        "url": "https://uno.test/",
        "redirects": "https://uno.test/login\r\n\r\n test.uno.app:/login ",
        "login_url": "https://uno.test/login",
    }
    for wrong in (
        {"name": ""},
        {"url": "http://uno.test"},
        {"redirects": "https://uno.test/login\nhttp://evil.test"},
        {"redirects": "\n".join(f"https://uno.test/{n}" for n in range(11))},
        {"login_url": "https://evil.test/login"},
        {"login_url": "javascript:alert(1)"},
    ):
        refused = await admin.post(path, data={**right, **wrong})
        assert refused.status_code == 422, wrong
        app = await app_of(apps)
        assert (app.name, app.app_url, app.redirect_uris) == (
            "One",
            "https://one.test",
            [],
        )
    assert (await admin.post(path, data=right)).is_redirect
    app = await app_of(apps)
    assert app.app_url == "https://uno.test" and app.login_url == right["login_url"]
    assert app.redirect_uris == ["https://uno.test/login", "test.uno.app:/login"]
    async with db():
        assert len(await App.get_all()) == 1, "it saved an app that was only checked"


async def test_keys(apps, admin, client):
    page = await admin.post(f"/admin/apps/{apps}/keys")
    new = re.search(r"login_[\w-]{40,}", page.text)[0]
    app = await app_of(apps)
    async with db():
        first, second = sorted(
            await AppKey.get_all(app_id=app.id), key=lambda key: key.id
        )
        assert second.key_hash == hash_key(new)
    remove = f"/admin/apps/{apps}/keys/%s/remove"
    assert (await admin.post(remove % first.id)).is_redirect
    assert (
        await client.get("/auth/methods", headers={"API-KEY": new})
    ).status_code == 200
    # Without any, the app would stop
    assert (await admin.post(remove % second.id)).status_code == 422
    assert (await admin.post(remove % 999_999)).status_code == 404
    for _ in range(6):
        last = await admin.post(f"/admin/apps/{apps}/keys")
    assert last.status_code == 422


async def test_a_key_of_another_app_is_not_removed_here(apps, admin):
    async with db(commit_on_exit=True):
        other, _ = await AppService.register(
            f"two-{uuid4().hex[:8]}", "Two", "https://two.test", ["password"]
        )
        await AppService.new_key(other)
        key = (await AppKey.get_all(app_id=other.id))[0]
    answer = await admin.post(f"/admin/apps/{apps}/keys/{key.id}/remove")
    assert answer.status_code == 404
    async with db():
        assert len(await AppKey.get_all(app_id=other.id)) == 2


async def test_turning_an_app_off_and_the_history(apps, admin, email, client):
    path = f"/admin/apps/{apps}"
    await admin.post(f"{path}/active", data={"on": "no"})
    await admin.post(f"{path}/active", data={"on": "no"})
    page = (await admin.get(path)).text
    assert "nobody logs in to this app" in page
    assert page.count("Turned off<small>") == 1 and email in page
    await admin.post(f"{path}/active", data={"on": "yes"})
    assert (await app_of(apps)).is_active
    # Who deletes the account leaves the history, without the email
    await admin.post("/delete-account", data={"password": PASSWORD})
    async with db():
        changes = await AppChange.get_all()
        assert len(changes) == 2 and all(change.user_id is None for change in changes)
        assert not await Consent.get_all(Consent.user_id.is_(None))


async def test_changing_the_language_stays_in_the_panel(apps, admin):
    for page, there in (
        (f"/admin/apps/{apps}", f"/admin/apps/{apps}"),
        (f"/admin/apps/{apps}/keys", f"/admin/apps/{apps}"),
        ("/admin", "/admin"),
        ("/admin/apps", "/"),
        ("/admin/apps/..//evil.test", "/"),
    ):
        form = {"language": "es", "page": page}
        answer = await admin.post("/language", data=form)
        assert answer.headers["location"] == there
