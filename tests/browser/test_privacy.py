"""The page about privacy, and deleting the account."""

import pytest
from playwright.sync_api import expect

from tests.browser.conftest import COMPUTER, PHONE
from tests.browser.test_pages import PASSWORD, sign_up


def delete_account(page):
    page.goto("/privacy")
    page.get_by_role("link", name="Delete account").click()
    page.get_by_label("Current password").fill(PASSWORD)
    page.get_by_role("button", name="Permanently delete my account").click()
    expect(page.get_by_text("Your account was deleted")).to_be_visible()


@pytest.mark.parametrize("size", [PHONE, COMPUTER], ids=["phone", "computer"])
def test_someone_deletes_the_account(open_page, email, size):
    page = open_page(size)
    sign_up(page, email)
    delete_account(page)
    page.goto("/")
    expect(page.get_by_role("button", name="Log in")).to_be_visible()


@pytest.mark.parametrize("locale", ["en-US", "pt-BR", "es-MX"])
def test_the_new_pages_fit_a_small_screen(open_page, locale):
    page = open_page({"width": 320, "height": 568}, locale=locale)
    for path in ("/privacy", "/delete-account"):
        page.goto(path)
        assert page.evaluate("document.documentElement.scrollWidth") <= 320, path
