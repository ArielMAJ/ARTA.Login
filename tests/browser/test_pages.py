"""Using the pages of the ARTA account as a person does."""

import re

import pytest
from playwright.sync_api import expect

from tests.browser.conftest import COMPUTER, PHONE, Mailbox

PASSWORD = "First-password-1!"
NEW_PASSWORD = "Second-password-2!"
PAGES = ("/login", "/signup", "/forgot-password", "/reset-password", "/confirm-email")


def sign_up(page, email):
    page.goto("/signup")
    page.get_by_label("Full name").fill("Ana Souza")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_role("heading", name="Your applications")).to_be_visible()


@pytest.mark.parametrize("size", [PHONE, COMPUTER], ids=["phone", "computer"])
def test_sign_up_confirm_and_log_out(open_page, link, email, size):
    page = open_page(size)
    sign_up(page, email)
    expect(page.get_by_text("has not been confirmed")).to_be_visible()

    page.goto(link("confirm-email", email))
    assert "token" not in page.url
    page.get_by_role("button", name="Confirm email").click()
    expect(page.get_by_role("heading", name="Your email is confirmed")).to_be_visible()
    page.get_by_role("link", name="Continue").click()
    expect(page.get_by_text("has not been confirmed")).to_have_count(0)

    page.get_by_role("button", name="Log out").click()
    expect(page).to_have_url(re.compile("/login$"))


def test_a_minute_before_another_email(open_page, email):
    page = open_page()
    page.clock.install()
    sign_up(page, email)
    button = page.get_by_role("button", name="Resend")
    expect(button).to_be_disabled()
    expect(button).to_have_text(re.compile(r"^Resend \((1:00|0:5\d)\)$"))
    page.clock.fast_forward(61_000)
    expect(button).to_be_enabled()
    expect(button).to_have_text("Resend")


def test_a_new_account_whose_email_was_not_sent(open_page, link, email):
    Mailbox.refused.add(email)
    page = open_page()
    sign_up(page, email)
    failed = page.get_by_role("alert").filter(has_text="could not be sent")
    expect(failed).to_be_visible()
    expect(page.get_by_text("Use the link sent to")).to_have_count(0)
    page.get_by_role("button", name="Resend").click()
    expect(failed).to_be_visible()

    Mailbox.refused.discard(email)
    page.get_by_role("button", name="Resend").click()
    expect(page.get_by_role("status")).to_contain_text("Email sent")
    expect(failed).to_have_count(0)
    page.goto(link("confirm-email", email))
    page.get_by_role("button", name="Confirm email").click()
    expect(page.get_by_role("heading", name="Your email is confirmed")).to_be_visible()


@pytest.mark.parametrize(
    ("locale", "text"),
    [
        ("en-US", "The email could not be sent."),
        ("pt-BR", "Não foi possível enviar o e-mail."),
        ("es-ES", "No se pudo enviar el correo."),
    ],
)
def test_a_new_password_while_no_email_goes(
    open_page, email, monkeypatch, locale, text
):
    monkeypatch.setattr(Mailbox, "is_down", True)
    page = open_page(locale=locale)
    page.goto("/forgot-password")
    page.locator("input[name=email]").fill(email)
    page.locator("main form button, form button.main").first.click()
    expect(page.get_by_role("alert")).to_contain_text(text)


def test_reset_the_password_and_change_the_language_midway(open_page, link, email):
    sign_up(open_page(), email)
    page = open_page()
    page.goto("/login")
    page.get_by_role("link", name="Forgot your password?").click()
    page.get_by_label("Email").fill(email)
    page.get_by_role("button", name="Send link").click()
    expect(page.get_by_role("heading", name="Check your email")).to_be_visible()

    page.goto(link("reset-password", email))
    page.locator(".languages summary").click()
    page.get_by_role("button", name="Português").click()
    page.get_by_label("Nova senha").fill(NEW_PASSWORD)
    page.get_by_role("button", name="Alterar senha").click()
    expect(page.get_by_role("status")).to_contain_text("Sua senha foi alterada")
    page.get_by_label("E-mail").fill(email)
    page.get_by_label("Senha", exact=True).fill(NEW_PASSWORD)
    page.get_by_role("button", name="Entrar").click()
    expect(page.get_by_role("heading", name="Suas aplicações")).to_be_visible()


@pytest.mark.parametrize("size", [PHONE, COMPUTER], ids=["phone", "computer"])
def test_change_the_name_and_the_password(open_page, email, size):
    page = open_page(size)
    sign_up(page, email)
    page.get_by_role("link", name="Edit account").click()
    page.get_by_label("Full name").fill("Ana Lima")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("status")).to_contain_text("name was changed")
    expect(page.get_by_label("Full name")).to_have_value("Ana Lima")

    page.get_by_label("Current password").fill("Wrong-password-1!")
    page.get_by_label("New password").fill(NEW_PASSWORD)
    page.get_by_role("button", name="Change password").click()
    expect(page.get_by_role("alert")).to_contain_text("Incorrect password")
    expect(page.get_by_role("alert")).to_be_in_viewport()
    page.problems.clear()
    page.get_by_label("Current password").fill(PASSWORD)
    page.get_by_label("New password").fill(NEW_PASSWORD)
    page.get_by_role("button", name="Change password").click()
    expect(page.get_by_role("status")).to_contain_text("password was changed")
    expect(page.get_by_role("status")).to_be_in_viewport()

    page.get_by_role("link", name="Your applications").click()
    expect(page.get_by_text("Ana Lima")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= size["width"]


def test_a_link_without_its_token(open_page):
    page = open_page()
    page.goto("/confirm-email")
    expect(page.get_by_role("alert")).to_contain_text("has expired or was already used")
    expect(page.get_by_role("button", name="Confirm email")).to_be_disabled()


def test_a_wrong_password_keeps_the_email(open_page, email):
    page = open_page()
    page.goto("/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password", exact=True).fill("wrong")
    page.get_by_role("button", name="Show").click()
    expect(page.get_by_label("Password", exact=True)).to_have_attribute("type", "text")
    page.get_by_role("button", name="Log in").click()
    expect(page.get_by_role("alert")).to_contain_text("Invalid email or password")
    expect(page.get_by_label("Email")).to_have_value(email)


def mode(page):
    return page.evaluate("document.documentElement.dataset.theme")


def drag(page, share):
    """Moves the thumb by this share of the way, slowly, without releasing it."""
    box = page.get_by_role("switch").bounding_box()
    dark = mode(page) == "dark"
    x, y = box["x"] + box["width"] * (0.75 if dark else 0.25), box["y"] + 20
    page.mouse.move(x, y)
    page.mouse.down()
    way = (box["width"] / 2 - 4) * share * (-1 if dark else 1)
    for step in range(1, 21):
        page.mouse.move(x + way * step / 20, y)
        page.wait_for_timeout(15)
    page.wait_for_timeout(50)


def test_light_and_dark(open_page):
    page = open_page(color_scheme="dark")
    page.goto("/login")
    switch = page.get_by_role("switch", name="Dark mode")
    expect(switch).to_be_checked()
    for side in (5, 80):
        before = mode(page)
        switch.click(position={"x": side, "y": 20})
        assert mode(page) != before
    page.wait_for_timeout(400)
    drag(page, 0.4)
    assert mode(page) == "dark"
    page.mouse.move(0, 0)
    page.mouse.up()
    page.reload()
    page.evaluate("localStorage.setItem('arta_theme', 'light')")
    page.reload()
    assert mode(page) == "light"
    drag(page, 0.8)
    assert mode(page) == "dark", "it changes before being released"
    page.mouse.up()
    assert mode(page) == "dark"
    page.reload()
    assert mode(page) == "dark"
    page.locator(".languages summary").click()
    page.get_by_role("button", name="Use device setting").click()
    expect(page.locator("#automatic")).to_have_attribute("aria-pressed", "true")
    page.emulate_media(color_scheme="light")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    expect(page.locator("body")).to_have_css("background-color", "rgb(238, 241, 246)")
    page.emulate_media(color_scheme="dark")
    expect(page.locator("body")).to_have_css("background-color", "rgb(16, 21, 29)")


def test_the_first_drawing_is_already_dark(open_page):
    page = open_page(color_scheme="dark")
    page.route("**/site.js", lambda route: route.abort())
    page.goto("/login")
    color = page.evaluate("getComputedStyle(document.body).backgroundColor")
    page.problems.clear()
    assert color == "rgb(16, 21, 29)"


@pytest.mark.parametrize("locale", ["en-US", "pt-BR", "es-MX"])
def test_nothing_goes_out_of_a_small_screen(open_page, email, locale):
    page = open_page({"width": 320, "height": 568}, locale=locale)
    for path in PAGES:
        page.goto(path)
        width = page.evaluate("document.documentElement.scrollWidth")
        assert width <= 320, path
        page.locator(".languages summary").click()
        box = page.locator(".languages form").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 320, path


def test_without_javascript(open_page, email):
    page = open_page(java_script_enabled=False)
    sign_up(page, email)
    expect(page.get_by_role("switch")).to_have_count(0)
