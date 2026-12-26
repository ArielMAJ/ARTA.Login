"""The page about privacy, and deleting the account."""

import pytest
from fastapi_async_sqlalchemy import db
from sqlalchemy import select

from src.configs.envs import Config
from src.database.models.users import User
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
    assert "Log in to verify" in (await browser.get("/delete-account")).text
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


async def test_nobody_manages_the_apps_from_here(browser, email):
    await sign_up(browser, email)
    assert "/admin" not in (await browser.get("/")).text
    for path in ("/admin", "/admin/apps", "/projects"):
        assert (await browser.get(path)).status_code == 404
        assert (await browser.post(path, data={})).status_code == 404
