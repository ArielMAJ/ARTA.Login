"""Logging in to another app with the ARTA account, and what could go wrong with it."""

import asyncio
import base64
import hashlib
import json
import secrets
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import jwt
import pytest
from fastapi_async_sqlalchemy import db
from sqlalchemy import delete, select, update

from src.database.models.apps import App
from src.database.models.openid import SigningKey
from src.database.models.users import User
from src.services import openid_service, signing_service
from src.services.app_service import AppService
from src.services.signing_service import SigningService
from src.utils import rate_limits, redis_client
from tests.e2e.site.test_site import (
    NEW_PASSWORD,
    PASSWORD,
    SITE,
    browser,
    email,
    log_in,
    open_browser,
    outbox,
    sign_up,
)

__all__ = ["browser", "email", "open_browser", "outbox", "pytestmark"]
pytestmark = pytest.mark.anyio
BACK = "https://one.test/login/arta"
PHONE = "test.one.app:/login"


class Client:
    """What an app does, with nothing of this repository."""

    def __init__(self, app: App, secret: str):
        self.slug, self.secret, self.id = app.slug, secret, app.id
        self.verifier = secrets.token_urlsafe(48)
        self.state, self.nonce = uuid4().hex, uuid4().hex

    def question(self, **changes) -> dict:
        digest = hashlib.sha256(self.verifier.encode()).digest()
        question = {
            "client_id": self.slug,
            "redirect_uri": BACK,
            "response_type": "code",
            "scope": "openid profile email",
            "state": self.state,
            "nonce": self.nonce,
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
            **changes,
        }
        return {key: value for key, value in question.items() if value is not None}

    def ask(self, browser, **changes):
        return browser.get("/oauth/authorize", params=self.question(**changes))

    def exchange(self, server, code, login=True, **changes):
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": BACK,
            "code_verifier": self.verifier,
            **({} if login else {"client_id": self.slug}),
            **changes,
        }
        auth = (self.slug, self.secret) if login else None
        return server.post("/oauth/token", data=form, auth=auth)


def answer_of(response) -> dict:
    assert response.status_code == 303, response.text
    where = response.headers["location"]
    assert where.startswith(f"{BACK}?") or where.startswith(f"{PHONE}?"), where
    return {key: value[0] for key, value in parse_qs(urlsplit(where).query).items()}


def flow_in(page: str) -> str:
    return page.split('name="flow" value="')[1].split('"')[0]


async def agree(browser, client, **changes) -> dict:
    page = await client.ask(browser, **changes)
    form = {"flow": flow_in(page.text), "answer": "yes"}
    return answer_of(await browser.post("/continue", data=form))


async def confirm_email(address: str) -> None:
    async with db(commit_on_exit=True):
        await db.session.execute(
            update(User).where(User.email == address).values(is_email_confirmed=True)
        )


@pytest.fixture
async def apps(open_browser):
    made = []
    try:
        async with db(commit_on_exit=True):
            for name in ("One", "Two"):
                slug = f"{name.lower()}-{uuid4().hex[:8]}"
                app, key = await AppService.register(
                    slug, name, f"https://{name.lower()}.test", ["arta"]
                )
                await AppService.set_redirects(app, [BACK, PHONE])
                made.append(Client(app, key))
        yield made
    finally:
        async with db(commit_on_exit=True):
            await db.session.execute(delete(App))


@pytest.fixture
def server(open_browser):
    """Without cookies and without saying where it comes from."""
    return open_browser(origin=None)


@pytest.fixture
async def person(browser, email):
    await sign_up(browser, email)
    await confirm_email(email)
    return browser


async def test_the_whole_login(apps, person, server, email):
    app, _ = apps
    asked = await app.ask(person)
    assert "Continue to One" in asked.text and email in asked.text
    # The browser refuses to send a form to a place that isn't here
    assert (
        "form-action 'self' https://one.test;"
        in asked.headers["content-security-policy"]
    )
    form = {"flow": flow_in(asked.text), "answer": "yes"}
    answer = answer_of(await person.post("/continue", data=form))
    assert answer["state"] == app.state and answer["iss"] == SITE

    got = await app.exchange(server, answer["code"])
    assert got.status_code == 200 and got.headers["cache-control"] == "no-store"
    tokens = got.json()
    # As any library does: it only knows the address
    where = (await server.get("/.well-known/openid-configuration")).json()
    keys = (await server.get(urlsplit(where["jwks_uri"]).path)).json()["keys"]
    assert all("d" not in key and "p" not in key for key in keys)
    kid = jwt.get_unverified_header(tokens["id_token"])["kid"]
    [key] = [jwt.PyJWK(key) for key in keys if key["kid"] == kid]
    who = jwt.decode(
        tokens["id_token"], key, ["RS256"], audience=app.slug, issuer=where["issuer"]
    )
    assert who["nonce"] == app.nonce and abs(who["auth_time"] - time.time()) < 60
    assert (who["email"], who["email_verified"], who["name"]) == (
        email,
        True,
        "Ana Souza",
    )
    bearer = {"Authorization": f"Bearer {tokens['access_token']}"}
    info = (await server.get("/oauth/userinfo", headers=bearer)).json()
    assert info["sub"] == who["sub"] and info["email"] == email

    # The next time it goes straight back
    assert "code" in answer_of(await app.ask(person))
    assert "code" in answer_of(await app.ask(person, prompt="none"))
    # And only for this app
    assert "Continue to Two" in (await apps[1].ask(person)).text


async def test_only_what_was_asked(apps, person, server):
    app, _ = apps
    code = (await agree(person, app, scope="openid"))["code"]
    tokens = (await app.exchange(server, code)).json()
    who = jwt.decode(tokens["id_token"], options={"verify_signature": False})
    assert not {"email", "name"} & set(who) and tokens["scope"] == "openid"


async def test_a_new_person_confirms_the_email_and_goes_back(
    apps, browser, server, outbox, email, open_browser
):
    app, _ = apps
    page = (await app.ask(browser)).text
    assert "to continue to One" in page
    flow = flow_in(page)
    form = {"name": "Ana Souza", "email": email, "password": PASSWORD, "flow": flow}
    created = await browser.post("/signup", data=form)
    assert created.headers["location"] == f"/continue?flow={flow}"
    waiting = await browser.get(created.headers["location"])
    assert "to continue to One" in waiting.text
    refused = await browser.post("/continue", data={"flow": flow, "answer": "yes"})
    assert "to continue to One" in refused.text, "it went without confirming"

    link = outbox.emails[-1]["link"]
    token, _, sent_flow = link.split("#token=")[1].partition("&flow=")
    assert sent_flow == flow
    phone = open_browser()
    confirmed = await phone.post("/confirm-email", data={"token": token, "flow": flow})
    assert "Continue to One" in confirmed.text
    # Another device isn't in the middle of that login, so it begins again in the app
    there = await phone.get(f"/continue?flow={flow}")
    assert there.headers["location"] == "https://one.test"
    assert "Continue to One" in (await browser.get(f"/continue?flow={flow}")).text
    form = {"flow": flow, "answer": "yes"}
    code = answer_of(await browser.post("/continue", data=form))["code"]
    assert (await app.exchange(server, code)).status_code == 200


async def test_a_new_person_without_the_email_stays_in_the_app(
    apps, browser, outbox, email
):
    outbox.status = 502
    flow = flow_in((await apps[0].ask(browser)).text)
    form = {"name": "Ana Souza", "email": email, "password": PASSWORD, "flow": flow}
    page = await browser.post("/signup", data=form)
    assert "could not be sent" in page.text and "To continue to One" in page.text
    outbox.status = 200
    sent = await browser.post("/send-confirmation", data={"flow": flow_in(page.text)})
    assert "Email sent" in sent.text and outbox.emails[-1]["link"].endswith(flow)


async def test_saying_no(apps, person):
    app, _ = apps
    flow = flow_in((await app.ask(person)).text)
    form = {"flow": flow, "answer": "no"}
    answer = answer_of(await person.post("/continue", data=form))
    assert answer["error"] == "access_denied" and "code" not in answer
    form = {"flow": flow, "answer": "yes"}
    assert (await person.post("/continue", data=form)).status_code == 400


@pytest.mark.parametrize(
    "uri",
    [
        None,
        "https://evil.test/login/arta",
        BACK + "/",
        BACK + "?x=1",
        "https://one.test/login/arta/../../evil",
        "https://one.test@evil.test/login/arta",
        "http://one.test/login/arta",
        "javascript:alert(1)",
    ],
)
async def test_the_answer_only_goes_to_registered_places(apps, person, uri):
    answer = await apps[0].ask(person, redirect_uri=uri)
    assert answer.status_code == 400 and "location" not in answer.headers
    assert "evil" not in answer.text


async def test_who_can_not_ask(apps, person):
    app, other = apps
    assert (await app.ask(person, client_id="nobody")).status_code == 400
    question = [*app.question().items(), ("redirect_uri", "https://evil.test")]
    twice = await person.get("/oauth/authorize", params=question)
    assert twice.status_code == 400
    async with db(commit_on_exit=True):
        await AppService.set_methods(other.slug, ["password"])
    assert (await other.ask(person)).status_code == 400


@pytest.mark.parametrize(
    "changes, error",
    [
        ({"response_type": "token"}, "unsupported_response_type"),
        ({"response_type": None}, "unsupported_response_type"),
        ({"scope": "email"}, "invalid_scope"),
        ({"code_challenge": None}, "invalid_request"),
        ({"code_challenge": "short"}, "invalid_request"),
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"code_challenge_method": None}, "invalid_request"),
        ({"response_mode": "fragment"}, "invalid_request"),
        ({"prompt": "none login"}, "invalid_request"),
        ({"max_age": "-1"}, "invalid_request"),
        ({"state": "s" * 2000}, "invalid_request"),
        ({"request": "x"}, "request_not_supported"),
    ],
)
async def test_wrong_questions(apps, person, changes, error):
    answer = answer_of(await apps[0].ask(person, **changes))
    assert answer["error"] == error and "code" not in answer


async def test_without_showing_anything(apps, browser, email):
    app, _ = apps
    answer = answer_of(await app.ask(browser, prompt="none"))
    assert answer["error"] == "login_required"
    await sign_up(browser, email)
    answer = answer_of(await app.ask(browser, prompt="none"))
    assert answer["error"] == "interaction_required"
    await confirm_email(email)
    answer = answer_of(await app.ask(browser, prompt="none"))
    assert answer["error"] == "consent_required"


async def test_asking_for_the_password_again(apps, person, email):
    app, _ = apps
    await agree(person, app)
    await asyncio.sleep(1.1)
    for question in ({"prompt": "login"}, {"max_age": "0"}):
        page = (await app.ask(person, **question)).text
        assert "to continue to One" in page and 'name="password"' in page
        flow = flow_in(page)
        assert 'name="password"' in (await person.get(f"/continue?flow={flow}")).text
        form = {"email": email, "password": PASSWORD, "flow": flow}
        there = (await person.post("/login", data=form)).headers["location"]
        assert "code" in answer_of(await person.get(there))
        await asyncio.sleep(1.1)
    assert "code" in answer_of(await app.ask(person, max_age="1000"))


async def test_a_code_works_once_and_only_for_who_asked(apps, person, server):
    app, other = apps
    for wrong in (
        {"code_verifier": secrets.token_urlsafe(48)},
        {"redirect_uri": PHONE},
        {"code": "x" * 43},
    ):
        code = (await agree(person, app, prompt="consent"))["code"]
        refused = await app.exchange(server, **{"code": code, **wrong})
        assert refused.json() == {"error": "invalid_grant"}, wrong
    code = answer_of(await app.ask(person))["code"]
    other.verifier = app.verifier
    assert (await other.exchange(server, code)).json() == {"error": "invalid_grant"}

    code = answer_of(await app.ask(person))["code"]
    tokens = (await app.exchange(server, code)).json()
    bearer = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert (await server.get("/oauth/userinfo", headers=bearer)).status_code == 200
    # Twice means that someone else has it, so what it opened closes
    assert (await app.exchange(server, code)).status_code == 400
    assert (await server.get("/oauth/userinfo", headers=bearer)).status_code == 401

    code = answer_of(await app.ask(person))["code"]
    many = await asyncio.gather(*(app.exchange(server, code) for _ in range(6)))
    assert sorted(a.status_code for a in many) == [200] + [400] * 5


async def test_the_secret_of_the_app(apps, person, server):
    app, other = apps
    await agree(person, app)
    code = answer_of(await app.ask(person))["code"]
    for secret in ("wrong", other.secret, ""):
        refused = await server.post(
            "/oauth/token", data={"code": code}, auth=(app.slug, secret)
        )
        assert refused.status_code == 401 and "www-authenticate" in refused.headers
    # A site can't say that it is an app of a phone
    assert (await app.exchange(server, code, login=False)).status_code == 401
    code = answer_of(await app.ask(person))["code"]
    form = {"client_id": app.slug, "client_secret": app.secret}
    assert (await app.exchange(server, code, login=False, **form)).status_code == 200


async def test_an_app_of_a_phone_has_no_secret(apps, person, server):
    app, _ = apps
    code = (await agree(person, app, redirect_uri=PHONE))["code"]
    got = await app.exchange(server, code, login=False, redirect_uri=PHONE)
    assert got.status_code == 200 and got.json()["id_token"]


async def test_what_was_opened_ends_with_the_password(apps, person, server, email):
    app, _ = apps
    await agree(person, app)
    code = answer_of(await app.ask(person))["code"]
    late = answer_of(await app.ask(person))["code"]
    tokens = (await app.exchange(server, code)).json()
    async with db(commit_on_exit=True):
        await db.session.execute(
            update(User)
            .where(User.email == email)
            .values(session_version=User.session_version + 1)
        )
    bearer = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert (await server.get("/oauth/userinfo", headers=bearer)).status_code == 401
    assert (await app.exchange(server, late)).json() == {"error": "invalid_grant"}


async def test_another_browser_does_not_continue_the_login(
    apps, person, open_browser, email
):
    """Someone sends the address of a login that they began."""
    app, _ = apps
    stranger = open_browser()
    flow = flow_in((await app.ask(stranger)).text)
    there = await person.get(f"/continue?flow={flow}")
    assert there.headers["location"] == "https://one.test"
    form = {"flow": flow, "answer": "yes"}
    there = await person.post("/continue", data=form)
    assert there.headers["location"] == "https://one.test"
    evil = open_browser(origin="https://evil.test")
    evil.cookies.update(dict(person.cookies))
    assert (await evil.post("/continue", data=form)).status_code == 403


async def test_changing_the_language_and_the_account_keeps_the_app(apps, person):
    flow = flow_in((await apps[0].ask(person)).text)
    form = {"language": "pt-BR", "page": "/oauth/authorize", "flow": flow}
    there = (await person.post("/language", data=form)).headers["location"]
    assert "Continuar para One" in (await person.get(there)).text
    there = (await person.post("/logout", data={"flow": flow})).headers["location"]
    assert "para continuar em One" in (await person.get(there)).text
    for wrong in ("https://evil.test", "a&next=//evil.test", "../x"):
        form = {"language": "en", "page": "/login", "flow": wrong}
        there = (await person.post("/language", data=form)).headers["location"]
        assert there == "/login"


async def test_a_wrong_login_keeps_the_app(apps, browser, email):
    flow = flow_in((await apps[0].ask(browser)).text)
    form = {"email": email, "password": NEW_PASSWORD, "flow": flow}
    wrong = await browser.post("/login", data=form)
    assert wrong.status_code == 401 and flow_in(wrong.text) == flow
    policy = wrong.headers["content-security-policy"].split("; ")
    assert "form-action 'self' https://one.test" in policy


async def test_old_logins_of_an_app_begin_again(apps, person, monkeypatch):
    flow = flow_in((await apps[0].ask(person)).text)
    monkeypatch.setattr(openid_service, "RESUME_SECONDS", -1)
    there = await person.get(f"/continue?flow={flow}")
    assert there.headers["location"] == "https://one.test"
    assert (await person.get("/continue?flow=nothing")).status_code == 400


async def test_the_keys_change_and_the_old_ones_still_check(apps, server, monkeypatch):
    async with db(commit_on_exit=True):
        await db.session.execute(delete(SigningKey))
    # Many at the same time make only one
    await asyncio.gather(*(server.get("/oauth/keys") for _ in range(5)))
    [first] = (await server.get("/oauth/keys")).json()["keys"]
    async with db():
        saved = await db.session.scalar(select(SigningKey.private_key))
        assert "PRIVATE" not in saved
        signed = await SigningService.sign({"a": 1})
    monkeypatch.setattr(
        signing_service, "CHANGE_AFTER", signing_service.timedelta(seconds=-1)
    )
    new, old = (await server.get("/oauth/keys")).json()["keys"]
    assert old == first and new["kid"] != old["kid"]
    assert jwt.decode(signed, jwt.PyJWK(old), ["RS256"]) == {"a": 1}


async def test_nothing_in_redis_can_be_used(apps, person):
    """Someone who reads it finds only hashes in the place of codes."""
    code = (await agree(person, apps[0]))["code"]
    names = redis_client.client().keys("login:*")
    assert names and not any(code in name for name in names)


async def test_limits_of_the_servers(apps, server, monkeypatch):
    monkeypatch.setattr(rate_limits.WRONG_KEYS, "times", 2)
    monkeypatch.setattr(rate_limits.WRONG_KEYS, "name", uuid4().hex)
    bad = [
        await server.post("/oauth/token", data={}, auth=("x", "y")) for _ in range(4)
    ]
    assert [a.status_code for a in bad] == [401, 401, 429, 429]


@pytest.mark.parametrize(
    "uri",
    [
        "http://one.test/login",
        "https://one.test/login#here",
        "https://user@one.test/login",
        "https://*.one.test/login",
        "myapp://login",
        "javascript:alert(1)",
        "com.app://host/login",
    ],
)
async def test_places_that_can_not_be_registered(open_browser, uri):
    with pytest.raises(ValueError):
        await AppService.set_redirects(App(), [uri])


async def test_the_page_of_an_app_that_begins_the_login(open_browser):
    app = App(app_url="https://one.test")
    for wrong in ("https://evil.test/a", "https://one.test.evil.test/a", "/a"):
        with pytest.raises(ValueError):
            await AppService.set_login_url(app, wrong)


async def test_wrong_basic_logins(server):
    for value in ("Basic", "Basic !!", "Basic " + base64.b64encode(b"a").decode()):
        answer = await server.post(
            "/oauth/token", data={}, headers={"Authorization": value}
        )
        assert answer.status_code == 401 and json.loads(answer.text)["error"]
    assert (await log_in(server, "a@example.com")).status_code == 403
