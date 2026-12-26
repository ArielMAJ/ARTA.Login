"""The pages of the ARTA account, and what someone could try against them."""

import asyncio
import re
from uuid import uuid4

import pytest
from fastapi_async_sqlalchemy import SQLAlchemyMiddleware, db
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from src.app import get_app
from src.configs.envs import Config
from src.database.models.apps import App
from src.database.models.users import User
from src.services.app_service import AppService
from src.site import app as site_app
from src.site import routes
from src.site.app import get_site
from src.site.pages import WORDS
from src.utils import rate_limits
from tests.e2e.entrypoints.test_email_links import NEW_PASSWORD, PASSWORD, outbox

__all__ = ["outbox"]
pytestmark = pytest.mark.anyio

SITE = "http://app"
LIMITS = (
    "LOGIN",
    "RESET",
    "CONFIRMATION",
    "SITE_TRIES",
    "SITE_ACCOUNTS",
    "SITE_REQUESTS",
)


@pytest.fixture
async def open_browser(monkeypatch, outbox, client):
    monkeypatch.setattr(Config, "SITE_URL", SITE)
    monkeypatch.setattr(
        routes, "ARTA", routes.ARTA.model_copy(update={"app_url": SITE})
    )
    for limit in LIMITS:
        monkeypatch.setattr(getattr(rate_limits, limit), "name", uuid4().hex)
    # The API of the other tests is in this process, which can only have one engine
    await client.get("/health")
    async with db():
        engine = db.session.bind
    monkeypatch.setattr(
        site_app,
        "SQLAlchemyMiddleware",
        lambda app, **_: SQLAlchemyMiddleware(
            app, custom_engine=engine, commit_on_exit=True
        ),
    )
    site = get_site()
    browsers = []

    def open_one(origin: str | None = SITE, language: str = "en") -> AsyncClient:
        headers = {
            "Accept-Language": language,
            **({"Origin": origin} if origin else {}),
        }
        browser = AsyncClient(
            transport=ASGITransport(app=site, raise_app_exceptions=False),
            base_url=SITE,
            headers=headers,
        )
        browsers.append(browser)
        return browser

    yield open_one
    for browser in browsers:
        await browser.aclose()


@pytest.fixture
def browser(open_browser):
    return open_browser()


@pytest.fixture
def email():
    return f"{uuid4().hex}@example.com"


def sign_up(browser, email, password=PASSWORD, name="Ana Souza"):
    form = {"name": name, "email": email, "password": password}
    return browser.post("/signup", data=form)


def log_in(browser, email, password=PASSWORD):
    return browser.post("/login", data={"email": email, "password": password})


async def is_in(browser) -> bool:
    return (await browser.get("/")).status_code == 200


async def test_sign_up_log_out_and_log_in(browser, email):
    assert (await browser.get("/")).headers["location"] == "/login"
    created = await sign_up(browser, email)
    assert (created.status_code, created.headers["location"]) == (303, "/")
    page = (await browser.get("/")).text
    assert email in page and "Ana Souza" in page
    assert (await browser.get("/login")).headers["location"] == "/"
    old = dict(browser.cookies)
    await browser.post("/logout")
    assert not await is_in(browser)
    browser.cookies.update(old)
    assert not await is_in(browser), "the old cookie came back to life"
    browser.cookies.clear()
    assert (await log_in(browser, f" {email.upper()} ", f" {PASSWORD} ")).is_redirect
    assert await is_in(browser)


async def test_two_devices_stay_logged_in(open_browser, email):
    phone, computer = open_browser(), open_browser()
    await sign_up(phone, email)
    await log_in(computer, email)
    assert await is_in(phone) and await is_in(computer)


async def test_wrong_password_and_no_account_look_the_same(browser, email):
    await sign_up(browser, email)
    browser.cookies.clear()
    wrong = await log_in(browser, email, NEW_PASSWORD)
    missing = await log_in(browser, "a" + email, NEW_PASSWORD)
    assert wrong.status_code == missing.status_code == 401
    assert wrong.text.replace(email, "") == missing.text.replace("a" + email, "")
    assert NEW_PASSWORD not in wrong.text


@pytest.mark.parametrize(
    "changed, error",
    [
        ({"name": "Ana"}, "name"),
        ({"password": "short"}, "password"),
        ({"password": "password1!"}, "password"),
        ({"password": "with\0null-1!"}, "password"),
        ({"email": "nothing"}, "email"),
        ({"email": "nu\0ll@example.com"}, "email"),
    ],
)
async def test_what_sign_up_refuses(browser, email, changed, error):
    answer = await sign_up(browser, **{"email": email, **changed})
    assert answer.status_code == 422
    assert WORDS["en"]["errors"][error] in answer.text


async def test_one_email_is_one_account(open_browser, email):
    tries = [sign_up(open_browser(), address) for address in (email, email.upper())]
    answers = await asyncio.gather(*tries)
    assert sorted(answer.status_code for answer in answers) == [303, 400]


async def test_confirm_from_another_device(open_browser, browser, outbox, email):
    await sign_up(browser, email)
    assert "Resend" in (await browser.get("/")).text
    token = outbox.token("confirm-email")
    phone = open_browser()
    await phone.get("/confirm-email")
    assert "Resend" in (await browser.get("/")).text, "opening it confirmed it"
    done = await phone.post("/confirm-email", data={"token": token})
    assert "Your email is confirmed" in done.text
    assert "Resend" not in (await browser.get("/")).text
    again = await phone.post("/confirm-email", data={"token": token})
    assert again.status_code == 400
    assert not await is_in(phone), "confirming doesn't log in"


async def test_send_the_confirmation_again(browser, outbox, email):
    await sign_up(browser, email)
    first = outbox.token("confirm-email")
    assert (await browser.post("/send-confirmation")).headers[
        "location"
    ] == "/?sent=true"
    assert outbox.token("confirm-email") != first
    for _ in range(5):
        last = await browser.post("/send-confirmation")
    assert last.status_code == 429 and email in last.text


async def test_the_page_says_how_long_to_wait(browser, outbox, email, monkeypatch):
    monkeypatch.setattr(Config, "EMAIL_WAIT_SECONDS", 60)
    await sign_up(browser, email)
    seconds = re.search(r'data-wait="(\d+)"', (await browser.get("/")).text)
    assert 50 < int(seconds[1]) <= 60
    early = await browser.post("/send-confirmation")
    assert early.status_code == 429 and WORDS["en"]["errors"]["too_soon"] in early.text
    # The last one did go
    assert WORDS["en"]["not_confirmed"].format(email=email) in early.text
    assert len(outbox.emails) == 1


async def test_reset_ends_every_login(open_browser, browser, outbox, email):
    await sign_up(browser, email)
    phone = open_browser(language="pt-PT,pt;q=0.9")
    asked = await phone.post("/forgot-password", data={"email": email})
    nobody = await phone.post("/forgot-password", data={"email": "a" + email})
    assert asked.status_code == 200 and asked.text == nobody.text
    assert outbox.emails[-1]["language"] == "pt-BR"
    token = outbox.token("reset-password")
    weak = await phone.post("/reset-password", data={"token": token, "password": "a"})
    assert weak.status_code == 422 and token in weak.text
    form = {"token": token, "password": NEW_PASSWORD}
    assert (await phone.post("/reset-password", data=form)).is_redirect
    assert (await phone.post("/reset-password", data=form)).status_code == 400
    assert not await is_in(browser)
    assert (await log_in(phone, email)).status_code == 401
    assert (await log_in(phone, email, NEW_PASSWORD)).is_redirect


@pytest.mark.parametrize(
    "origin", [None, "null", "https://evil.test", "http://app.evil"]
)
@pytest.mark.parametrize(
    "path", ["/login", "/signup", "/logout", "/send-confirmation", "/language"]
)
async def test_forms_of_other_sites(open_browser, origin, path):
    answer = await open_browser(origin).post(path, data={"email": "a", "password": "b"})
    assert answer.status_code == 403
    assert "set-cookie" not in answer.headers


async def test_nothing_that_is_written_runs(browser):
    attack = '"><script>alert(1)</script>'
    for path in ("/login", "/signup", "/forgot-password", "/reset-password"):
        form = {"email": attack, "name": attack, "token": attack, "password": "x"}
        answer = await browser.post(path, data=form)
        assert "<script>alert" not in answer.text


async def test_headers(browser, email):
    for path in ("/login", "/nothing", "/static/site.css"):
        headers = (await browser.get(path)).headers
        assert "default-src 'none'" in headers["content-security-policy"]
        assert "unsafe" not in headers["content-security-policy"]
        assert headers["x-content-type-options"] == "nosniff"
    assert (await browser.get("/login")).headers["cache-control"] == "no-store"
    cookie = (await sign_up(browser, email)).headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie


async def test_the_api_is_not_here(browser):
    for path in ("/auth/token", "/user/register", "/auth/password-reset", "/docs"):
        assert (await browser.get(path)).status_code == 404
        assert (await browser.post(path, json={})).status_code == 404


async def test_the_login_of_the_site_opens_nothing_in_the_api(client, browser, email):
    await sign_up(browser, email)
    token = browser.cookies["arta"]
    headers = {"Authorization": f"Bearer {token}"}
    assert (await client.get("/user/me", headers=headers)).status_code == 401
    login = await client.post(
        "/auth/token", data={"username": email, "password": PASSWORD}
    )
    browser.cookies.clear()
    browser.cookies.set("arta", login.json()["access_token"])
    assert not await is_in(browser)


async def test_limits(browser, monkeypatch, email):
    monkeypatch.setattr(rate_limits.SITE_TRIES, "times", 3)
    answers = [await log_in(browser, f"{n}{email}") for n in range(4)]
    assert [a.status_code for a in answers] == [401, 401, 401, 429]
    # What the visitor writes there is not believed
    lie = await browser.post(
        "/login", data={"email": email}, headers={"X-Forwarded-For": "1.2.3.4"}
    )
    assert lie.status_code == 429


async def test_huge_forms(browser):
    answer = await browser.post("/login", data={"email": "a" * 40_000})
    # The one that reads forms turns the 413 into this
    assert answer.status_code in (400, 413)
    assert (await log_in(browser, "a" * 5_000)).status_code == 422


async def test_language(browser):
    form = {"language": "es", "page": "/signup"}
    assert (await browser.post("/language", data=form)).headers["location"] == "/signup"
    page = (await browser.get("/signup")).text
    assert '<html lang="es">' in page and "Crear cuenta" in page
    for page in ("https://evil.test", "//evil.test", "/logout"):
        form = {"language": "xx", "page": page}
        assert (await browser.post("/language", data=form)).headers["location"] == "/"


async def test_only_apps_with_the_arta_login_show_up(browser, email):
    await sign_up(browser, email)
    try:
        async with db(commit_on_exit=True):
            for name, method in (("Shown", "arta"), ("Alone", "password")):
                slug = f"{name.lower()}-{uuid4().hex[:8]}"
                await AppService.register(slug, name, f"https://{slug}.test", [method])
        page = (await browser.get("/")).text
        assert "Shown" in page and "Alone" not in page
    finally:
        async with db(commit_on_exit=True):
            await db.session.execute(delete(User).where(User.app_id.is_not(None)))
            await db.session.execute(delete(App))


def change(browser, **form):
    return browser.post("/account", data=form)


async def test_changing_the_name(open_browser, email):
    browser, stranger = open_browser(), open_browser()
    await sign_up(browser, email)
    assert (await stranger.get("/account")).headers["location"] == "/login"
    answer = await change(stranger, what="name", name="Eva Lima")
    assert answer.headers["location"] == "/login"
    done = await change(browser, what="name", name="  Ana Maria  Lima ")
    assert done.status_code == 303
    page = (await browser.get(done.headers["location"])).text
    assert WORDS["en"]["name_changed"] in page and "Ana Maria  Lima" in page
    for wrong in ("Ana", "<b>Ana</b> Lima", "Ana Li\0ma", "a b" * 200, ""):
        answer = await change(browser, what="name", name=wrong)
        assert answer.status_code == 422 and "<b>" not in answer.text
    assert "Ana Maria" in (await browser.get("/")).text
    # What isn't of this form is left alone
    await change(browser, what="name", name="Ana Lima", email="other@example.com")
    assert email in (await browser.get("/")).text


async def test_changing_the_password(open_browser, outbox, email):
    browser, other = open_browser(), open_browser()
    await sign_up(browser, email)
    await log_in(other, email)
    await other.post("/forgot-password", data={"email": email})
    link = outbox.token("reset-password")
    old = dict(browser.cookies)
    wrong = await change(browser, what="password", current="no", password=NEW_PASSWORD)
    assert wrong.status_code == 401 and NEW_PASSWORD not in wrong.text
    weak = await change(browser, what="password", current=PASSWORD, password="short")
    assert weak.status_code == 422
    assert await is_in(other), "nothing changed yet"

    done = await change(
        browser, what="password", current=PASSWORD, password=NEW_PASSWORD
    )
    assert done.status_code == 303 and await is_in(browser)
    assert not await is_in(other), "every other device has to log in again"
    other.cookies.clear()
    other.cookies.update(old)
    assert not await is_in(other), "nor does the login from before work"
    other.cookies.clear()
    assert (await log_in(other, email)).status_code == 401
    # A link from before doesn't change it back
    form = {"token": link, "password": PASSWORD}
    assert (await other.post("/reset-password", data=form)).status_code == 400
    assert (await log_in(other, email, NEW_PASSWORD)).is_redirect
    assert outbox.emails[-1]["template"] == "password-changed"


async def test_nobody_guesses_the_password_from_an_open_browser(browser, email):
    await sign_up(browser, email)
    form = {"what": "password", "password": NEW_PASSWORD}
    for number in range(10):
        assert (await change(browser, current=str(number), **form)).status_code == 401
    # Neither with the right one, until some time passes
    assert (await change(browser, current=PASSWORD, **form)).status_code == 429


async def test_another_site_can_not_change_the_account(open_browser, email):
    browser = open_browser()
    await sign_up(browser, email)
    evil = open_browser("https://evil.test")
    evil.cookies.update(dict(browser.cookies))
    assert (await change(evil, what="name", name="Eva Lima")).status_code == 403
    assert "Ana Souza" in (await browser.get("/")).text


async def test_only_admins_see_the_backoffice(open_browser, email, monkeypatch):
    admin, other = open_browser(), open_browser()
    await sign_up(admin, email)
    await sign_up(other, "other" + email)
    try:
        async with db(commit_on_exit=True):
            for slug, name in (("backoffice", "ARTA Backoffice"), ("shop", "Shop")):
                await AppService.register(slug, name, f"https://{slug}.test", ["arta"])
            found = await User.get(email=email, app_id=None)
        # Without the setting, nobody
        assert "Backoffice" not in (await admin.get("/")).text
        monkeypatch.setattr(Config, "ADMIN_IDS", (str(found.public_id),))
        page = (await admin.get("/")).text
        # Apart, and after the others even if its name comes first
        assert page.index("Shop") < page.index("<hr>") < page.index("ARTA Backoffice")
        page = (await other.get("/")).text
        assert "Shop" in page and "Backoffice" not in page and "<hr>" not in page
        # With nothing else to show, there is no line and nothing to explain
        async with db(commit_on_exit=True):
            await (await App.get(slug="shop")).update(is_active=False)
        page = (await admin.get("/")).text
        assert "ARTA Backoffice" in page and "<hr>" not in page
        words = WORDS["en"]["no_apps"].split(".")[0]
        assert words not in page and words in (await other.get("/")).text
    finally:
        async with db(commit_on_exit=True):
            await db.session.execute(delete(User).where(User.app_id.is_not(None)))
            await db.session.execute(delete(App))


def test_no_word_has_the_name_of_something_of_the_templates():
    """`a.keys` shows a piece of Python, and not the word."""

    def names(words):
        if isinstance(words, dict):
            return {*words, *(name for word in words.values() for name in names(word))}
        if isinstance(words, list):
            return {name for word in words for name in names(word)}
        return set()

    assert not names(WORDS["en"]) & set(dir({}))


def shape(words):
    """Which words there are, and what each one waits for."""
    if isinstance(words, dict):
        return {key: shape(value) for key, value in words.items()}
    if isinstance(words, list):
        return [shape(value) for value in words]
    return bool(words), sorted(re.findall(r"{\w+}", words))


def test_languages_have_the_same_words():
    assert set(WORDS) == {"en", "pt-BR", "es"}
    for words in WORDS.values():
        assert shape(words) == shape(WORDS["en"])


def test_the_site_needs_its_address():
    with pytest.raises(RuntimeError):
        get_site()
    assert get_app().title == "ARTA.SSO"


async def test_a_new_account_says_that_the_email_didnt_go(browser, outbox, email):
    outbox.status = 502
    page = await sign_up(browser, email)
    assert "could not be sent" in page.text and "Resend" in page.text
    assert "link sent to" not in page.text
    # The account exists, and is open
    assert await is_in(browser)
    outbox.status = 200
    assert (await browser.post("/send-confirmation")).is_redirect
    assert outbox.token("confirm-email")


async def test_a_new_password_when_no_email_goes(browser, outbox, email):
    outbox.is_down = True
    page = await browser.post("/forgot-password", data={"email": email})
    assert page.status_code == 503 and "could not be sent" in page.text
