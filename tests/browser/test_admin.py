"""The panel of the apps, the page about privacy, and deleting the account."""

import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from tests.browser.conftest import ADMIN, COMPUTER, PHONE
from tests.browser.test_apps import app
from tests.browser.test_pages import PASSWORD, sign_up

__all__ = ["app"]


def confirm(page, link, email):
    page.goto(link("confirm-email", email))
    page.get_by_role("button", name="Confirm email").click()
    expect(page.get_by_text("Your email is confirmed")).to_be_visible()


def delete_account(page):
    page.goto("/privacy")
    page.get_by_role("link", name="Delete account").click()
    page.get_by_label("Your password").fill(PASSWORD)
    page.get_by_role("button", name="Delete my account forever").click()
    expect(page.get_by_text("Your account was deleted")).to_be_visible()


@pytest.mark.parametrize("size", [PHONE, COMPUTER], ids=["phone", "computer"])
def test_the_panel_from_the_beginning(app, open_page, link, size):
    page = open_page(size)
    sign_up(page, ADMIN)
    confirm(page, link, ADMIN)
    page.goto("/")
    page.get_by_role("link", name="Manage apps").click()
    page.get_by_label("Your password").fill(PASSWORD)
    page.get_by_role("button", name="Continue").click()

    slug = f"made-{uuid4().hex[:8]}"
    page.get_by_label("Id").fill(slug)
    page.get_by_label("Name").fill(f"App {slug}")
    page.get_by_label("Address").fill("https://made.example.com")
    page.get_by_role("button", name="Create app").click()
    expect(page.locator("code.key")).to_have_text(re.compile("^login_"))

    page.get_by_label("ARTA account").check()
    page.get_by_role("button", name="Save").first.click()
    expect(page.get_by_text("Saved.")).to_be_visible()
    expect(page.get_by_text("nowhere to go back to")).to_be_visible()
    expect(page.locator("code.key")).to_have_count(0)
    expect(page.get_by_label("Google")).to_be_disabled()
    page.get_by_label("Where the ARTA login goes back to").fill(
        "https://made.example.com/login/arta"
    )
    page.get_by_role("button", name="Save").nth(1).click()
    expect(page.get_by_text("nowhere to go back to")).to_have_count(0)
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= size["width"]

    page.get_by_role("button", name="Turn off").click()
    expect(page.get_by_role("button", name="Turn on")).to_be_visible()
    page.get_by_role("link", name=re.compile("Manage apps")).click()
    expect(page.get_by_role("link", name=f"App {slug}")).to_contain_text("Turned off")
    delete_account(page)
    page.goto("/admin")
    expect(page.get_by_text("This page doesn't exist")).to_be_visible()


@pytest.mark.parametrize("locale", ["en-US", "pt-BR", "es-MX"])
def test_the_new_pages_fit_a_small_screen(open_page, locale):
    page = open_page({"width": 320, "height": 568}, locale=locale)
    for path in ("/privacy", "/delete-account"):
        page.goto(path)
        assert page.evaluate("document.documentElement.scrollWidth") <= 320, path
