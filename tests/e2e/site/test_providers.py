"""Opening the account of an app with Google, Apple and GitHub, which here are pretend ones."""

import asyncio
import json
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi_async_sqlalchemy import db
from sqlalchemy import delete

from src.configs.envs import Config
from src.database.models.apps import App
from src.database.models.users import User
from src.services import provider_service
from src.services.app_service import AppService
from src.services.provider_service import (
    APPLE,
    GITHUB,
    GITHUB_EMAILS,
    GITHUB_USER,
    GOOGLE,
    challenge_of,
    name_in,
)
from src.site import external
from src.utils import rate_limits
from tests.e2e.entrypoints.test_apps import Caller
from tests.e2e.site.test_external import set_rules
from tests.e2e.site.test_openid import BACK, Client, answer_of
from tests.e2e.site.test_site import (
    NEW_PASSWORD,
    SITE,
    browser,
    email,
    open_browser,
    outbox,
)

__all__ = ["browser", "email", "open_browser", "outbox", "pytestmark"]
pytestmark = pytest.mark.anyio

SIGNING = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ANOTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)
APPLE_KEY = ec.generate_private_key(ec.SECP256R1())


def pem(key) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


class Pretend:
    """All of them. What a test changes in `claims` and `answer` is what they say."""

    def __init__(self, outbox):
        self.outbox = outbox
        self.asked: dict[str, dict] = {}
        """What the page of the login received, by code"""
        self.claims: dict = {}
        self.answer: httpx.Response | None = None
        self.people: dict[str, dict] = {}
        """Who each token of GitHub is of"""
        self.answers: dict[str, httpx.Response] = {}
        """Of GitHub, by address"""
        self.key, self.algorithm, self.kid = SIGNING, "RS256", "first"
        self.keys_asked = 0

    def log_in(self, provider, address: str, **claims) -> dict:
        """The person says yes there. Returns what comes back to the site."""
        assert address.startswith(f"{provider.authorize_url}?")
        asked = {k: v[0] for k, v in parse_qs(urlsplit(address).query).items()}
        code = uuid4().hex
        self.asked[code] = {**asked, "claims": claims}
        return {"state": asked["state"], "code": code}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith("http://notifications/"):
            return self.outbox(request)
        if url in (GOOGLE.keys_url, APPLE.keys_url):
            self.keys_asked += 1
            public = jwt.algorithms.RSAAlgorithm.to_jwk(
                SIGNING.public_key(), as_dict=True
            )
            key = {**public, "kid": "first", "use": "sig", "alg": "RS256"}
            return httpx.Response(200, json={"keys": [key]})
        if url in (GITHUB_USER, GITHUB_EMAILS):
            person = self.people[request.headers["Authorization"]]
            what = person["user"] if url == GITHUB_USER else person["emails"]
            return self.answers.get(url) or httpx.Response(200, json=what)
        assert url in (GOOGLE.token_url, APPLE.token_url, GITHUB.token_url), url
        if self.answer:
            return self.answer
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        asked = self.asked.pop(form["code"], None)
        if not asked or form["redirect_uri"] != asked["redirect_uri"]:
            return httpx.Response(400, json={"error": "invalid_grant"})
        if url == GITHUB.token_url:
            # Without this header it answers with a form
            assert request.headers["Accept"] == "application/json"
            assert form["client_secret"] == "github-secret"
            assert challenge_of(form["code_verifier"]) == asked["code_challenge"]
            token = f"gho_{uuid4().hex}"
            self.people[f"Bearer {token}"] = asked["claims"]
            return httpx.Response(200, json={"access_token": token, "scope": ""})
        self._check_secret(url, form, asked)
        now = int(time.time())
        claims = {
            "iss": (GOOGLE if url == GOOGLE.token_url else APPLE).issuers[0],
            "aud": asked["client_id"],
            "iat": now,
            "exp": now + 600,
            "nonce": asked["nonce"],
            "email_verified": True,
            **asked["claims"],
            **self.claims,
        }
        claims = {name: value for name, value in claims.items() if value is not None}
        token = jwt.encode(claims, self.key, self.algorithm, headers={"kid": self.kid})
        return httpx.Response(200, json={"id_token": token, "access_token": "secret"})

    @staticmethod
    def _check_secret(url: str, form: dict, asked: dict) -> None:
        if url == GOOGLE.token_url:
            assert form["client_secret"] == "google-secret"
            assert challenge_of(form["code_verifier"]) == asked["code_challenge"]
            return
        secret = jwt.decode(
            form["client_secret"],
            APPLE_KEY.public_key(),
            algorithms=["ES256"],
            audience="https://appleid.apple.com",
        )
        assert (secret["iss"], secret["sub"]) == ("TEAM", "test.arta.site")
        assert jwt.get_unverified_header(form["client_secret"])["kid"] == "KEY"


@pytest.fixture
def pretend(monkeypatch, outbox):
    there = Pretend(outbox)
    monkeypatch.setattr(
        httpx, "AsyncHTTPTransport", lambda **_: httpx.MockTransport(there)
    )
    monkeypatch.setattr(provider_service, "_keys", {})
    for name, value in {
        "GOOGLE_CLIENT_ID": "google-id",
        "GOOGLE_CLIENT_SECRET": "google-secret",
        "APPLE_CLIENT_ID": "test.arta.site",
        "APPLE_TEAM_ID": "TEAM",
        "APPLE_KEY_ID": "KEY",
        "APPLE_PRIVATE_KEY": pem(APPLE_KEY),
        "GITHUB_CLIENT_ID": "github-id",
        "GITHUB_CLIENT_SECRET": "github-secret",
    }.items():
        monkeypatch.setattr(Config.PROVIDERS, name, value, raising=False)
    return there


class Server(Caller):
    """Of an app whose accounts are here, and the browser of who uses it."""

    def __init__(self, client, app, key, pretend):
        super().__init__(client, key)
        self.site, self.pretend = Client(app, key), pretend

    def begin(self, browser, name, **changes):
        question = self.site.question(**{"scope": None, **changes})
        return browser.get(f"/external/{name}", params=question)

    async def back(self, browser, name, came, **more):
        path = f"/external/{name}/callback"
        if name != "apple":
            return await browser.get(path, params={**came, **more})
        # From the page of Apple, and not from here
        headers = {"Origin": "https://appleid.apple.com"}
        return await browser.post(path, data={**came, **more}, headers=headers)

    async def code(self, browser, where="google", more=None, **claims) -> dict:
        begun = await self.begin(browser, where)
        assert begun.status_code == 303, begun.text
        provider = provider_service.PROVIDERS[where]
        came = self.pretend.log_in(provider, begun.headers["location"], **claims)
        answer = answer_of(await self.back(browser, where, came, **(more or {})))
        assert answer["state"] == self.site.state and answer["iss"] == SITE
        return {
            "code": answer.get("code", ""),
            "code_verifier": self.site.verifier,
            "redirect_uri": BACK,
            **({"error": answer["error"]} if "error" in answer else {}),
        }

    async def open(self, browser, where="google", token=None, more=None, **claims):
        body = await self.code(browser, where, more, **claims)
        assert "error" not in body, body
        return await self.ask("POST", "/auth/external/open", token, json=body)

    async def go_on(self, what, **body):
        return await self.ask("POST", f"/auth/external/{what}", json=body)

    async def enter(self, browser, where="google", more=None, **claims) -> dict:
        """The account, made now if there was none."""
        opened = (await self.open(browser, where, more=more, **claims)).json()
        if opened["missing"]:
            assert opened["missing"] == "account"
            made = await self.go_on("create", ticket=opened["ticket"])
            opened = made.json()
        return (await self.ask("GET", "/user/me", opened["access_token"])).json()


@pytest.fixture
async def servers(open_browser, client, pretend):
    made = []
    try:
        async with db(commit_on_exit=True):
            for name in ("one", "two"):
                app, key = await AppService.register(
                    f"{name}-{uuid4().hex[:8]}",
                    name.title(),
                    "https://one.test",
                    ["password", "google", "apple", "github"],
                )
                await AppService.set_redirects(app, [BACK])
                made.append(Server(client, app, key, pretend))
        yield made
    finally:
        async with db(commit_on_exit=True):
            await db.session.execute(delete(User).where(User.app_id.is_not(None)))
            await db.session.execute(delete(App))


@pytest.fixture
def gmail(email):
    return email.replace("example.com", "gmail.com")


async def test_someone_new_with_google(servers, browser, gmail):
    one, two = servers
    me = {"sub": "123", "email": gmail.upper(), "name": "Ana María O'Neil 3"}
    first = await one.enter(browser, **me)
    assert (first["email"], first["name"]) == (gmail, "Ana María O'Neil")
    assert first["is_email_confirmed"] and first["language"] == "en"
    # The email can change there, and the person is the same
    again = await one.enter(browser, **{**me, "email": f"new-{gmail}"})
    assert again["id"] == first["id"]
    # In another app it is another account
    assert (await two.enter(browser, **me))["id"] != first["id"]


async def test_someone_new_with_apple(servers, browser):
    one, _ = servers
    hidden = f"{uuid4().hex[:10]}@privaterelay.appleid.com"
    me = {"sub": "000.abc", "email": hidden, "email_verified": "true"}
    named = {"user": json.dumps({"name": {"firstName": "Zé", "lastName": "Dias"}})}
    first = await one.enter(browser, "apple", named, **me)
    assert (first["email"], first["name"]) == (hidden, "Zé Dias")
    assert first["is_email_confirmed"]
    # It only says the name once
    assert (await one.enter(browser, "apple", **me))["id"] == first["id"]
    # And without one, the letters of a hidden address aren't a name
    other = {**me, "sub": "000.def", "email": f"x{hidden}"}
    assert (await one.enter(browser, "apple", **other))["name"] == "ARTA"


def of_github(email, number=583231, **user) -> dict:
    """With the emails that people have there, besides the main one."""
    return {
        "user": {"id": number, "login": "octo-ana", "name": "Ana Dias", **user},
        "emails": [
            {"email": f"old-{email}", "primary": False, "verified": True},
            {"email": email.upper(), "primary": True, "verified": True},
        ],
    }


async def test_someone_new_with_github(servers, browser, email, outbox):
    one, _ = servers
    before = len(outbox.emails)
    first = await one.enter(browser, "github", **of_github(email))
    assert (first["email"], first["name"]) == (email, "Ana Dias")
    # It was confirmed there once, and here it is the usual link
    assert not first["is_email_confirmed"] and len(outbox.emails) == before + 1
    # Changing the user name, the name and the email there, the person is the same
    renamed = of_github(f"new-{email}", login="another", name=None)
    assert (await one.enter(browser, "github", **renamed))["id"] == first["id"]
    # And whoever takes the user name that was left is someone else
    taken = of_github(f"x{email}", number=99, name=None)
    other = await one.enter(browser, "github", **taken)
    assert other["id"] != first["id"] and other["name"] == "octo-ana"


async def test_what_is_asked_to_github(servers, browser):
    one, _ = servers
    address = (await one.begin(browser, "github")).headers["location"]
    asked = {k: v[0] for k, v in parse_qs(urlsplit(address).query).items()}
    assert asked["scope"] == "user:email" and "nonce" not in asked
    assert asked["redirect_uri"] == f"{SITE}/external/github/callback"
    assert asked["code_challenge_method"] == "S256"


async def test_an_email_of_github_opens_nothing(servers, browser, email):
    one, _ = servers
    await one.register(email, NEW_PASSWORD)
    opened = (await one.open(browser, "github", **of_github(email))).json()
    assert opened["missing"] == "password" and opened["access_token"] is None


async def test_only_the_main_email_of_github_and_verified(servers, browser, email):
    one, _ = servers
    me = of_github(email)
    for emails in (
        [],
        [me["emails"][0]],
        [{"email": email, "primary": True, "verified": False}],
        [{"email": email, "primary": True, "verified": "true"}],
        [None, "x"],
    ):
        refused = await one.open(browser, "github", **{**me, "emails": emails})
        assert refused.json()["detail"][0]["type"] == "no_email", emails


async def test_answers_of_github_that_do_not_count(servers, browser, pretend, email):
    one, _ = servers
    me = of_github(email)
    for wrong in (None, "583231", True, 0, 1.5):
        body = await one.code(browser, "github", **of_github(email, number=wrong))
        assert body["error"] == "server_error", wrong
    for url in (GITHUB_USER, GITHUB_EMAILS):
        for answer in (
            httpx.Response(401, json={"message": "Bad credentials"}),
            httpx.Response(200, json="x"),
            httpx.Response(200, text="<html>"),
        ):
            pretend.answers = {url: answer}
            body = await one.code(browser, "github", **me)
            assert body["error"] == "server_error"
    for answer in (
        # It says what is wrong with a 200
        {"error": "bad_verification_code"},
        {"error": "x", "access_token": "gho_x"},
        {"access_token": None},
        {"access_token": "a\r\nX: b"},
    ):
        pretend.answer = httpx.Response(200, json=answer)
        body = await one.code(browser, "github", **me)
        assert body["error"] == "server_error", answer


def test_what_apple_sends_as_a_name():
    assert name_in('{"name": {"firstName": "Zé"}}') == "Zé"
    for wrong in ("", "[]", "null", '{"name": []}', '{"name": {"firstName": 3}}'):
        assert name_in(wrong) == ""


async def test_an_email_alone_opens_nothing(servers, browser, gmail):
    one, _ = servers
    account = (await one.register(gmail, NEW_PASSWORD)).json()["id"]
    me = {"sub": "123", "email": gmail}
    opened = (await one.open(browser, **me)).json()
    assert opened["missing"] == "password" and opened["access_token"] is None
    ticket = opened["ticket"]
    assert (await one.go_on("create", ticket=ticket)).status_code == 400
    ticket = (await one.open(browser, **me)).json()["ticket"]
    wrong = await one.go_on("connect", ticket=ticket, password="Not-this-one-1!")
    assert wrong.status_code == 401
    right = await one.go_on("connect", ticket=ticket, password=NEW_PASSWORD)
    assert right.status_code == 200
    # From now on, straight in
    token = (await one.open(browser, **me)).json()["access_token"]
    assert (await one.ask("GET", "/user/me", token)).json()["id"] == account
    shown = (await one.ask("GET", "/auth/external", token)).json()
    assert shown == {"providers": ["google"], "has_password": True}
    gone = await one.ask(
        "POST", "/auth/external/disconnect", token, json={"provider": "google"}
    )
    assert gone.status_code == 204
    again = await one.open(browser, **me)
    assert again.json()["missing"] == "password"


async def test_the_same_number_in_google_and_in_apple_is_not_the_same_person(
    servers, browser, gmail
):
    one, _ = servers
    first = await one.enter(browser, "google", sub="123", email=gmail)
    other = await one.enter(browser, "apple", sub="123", email=f"other-{gmail}")
    assert first["id"] != other["id"]


async def test_an_address_that_can_be_of_someone_else_by_now(
    servers, browser, email, outbox
):
    """Google only answers for its own addresses, and for the ones of its companies."""
    one, _ = servers
    before = len(outbox.emails)
    me = await one.enter(browser, sub="1", email=email, name="Ana Dias")
    assert not me["is_email_confirmed"]
    assert len(outbox.emails) == before + 1  # The usual link, to confirm it
    # The app can have its emails turned off
    opened = await one.open(browser, sub="4", email=f"d{email}")
    ticket = opened.json()["ticket"]
    quiet = await one.go_on("create", ticket=ticket, send_email=False)
    assert quiet.status_code == 200 and len(outbox.emails) == before + 1
    of_company = await one.enter(browser, sub="2", email=f"b{email}", hd="example.com")
    assert of_company["is_email_confirmed"]
    unproven = await one.enter(
        browser, "apple", sub="3", email=f"c{email}", email_verified=False
    )
    assert not unproven["is_email_confirmed"]


async def test_without_an_email(servers, browser, gmail):
    one, _ = servers
    refused = await one.open(browser, "apple", sub="9")
    assert refused.status_code == 400
    assert refused.json()["detail"][0]["type"] == "no_email"
    # Who already has an account doesn't need it
    known = await one.enter(browser, "apple", sub="8", email=gmail)
    assert (await one.enter(browser, "apple", sub="8"))["id"] == known["id"]


async def test_giving_up(servers, browser):
    one, _ = servers
    for name, error in (
        ("google", "access_denied"),
        ("apple", "user_cancelled_authorize"),
        ("github", "access_denied"),
    ):
        begun = await one.begin(browser, name)
        state = parse_qs(urlsplit(begun.headers["location"]).query)["state"][0]
        came = {"state": state, "error": error}
        assert answer_of(await one.back(browser, name, came)) == {
            "error": "access_denied",
            "state": one.site.state,
            "iss": SITE,
        }


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://evil.test"},
        {"aud": "another-app"},
        {"aud": None},
        {"exp": 1},
        {"exp": None},
        {"nonce": "another"},
        {"nonce": None},
        {"sub": None},
    ],
)
async def test_answers_that_do_not_count(servers, browser, pretend, gmail, claims):
    one, _ = servers
    pretend.claims = claims
    body = await one.code(browser, sub="123", email=gmail)
    assert body["error"] == "server_error" and not body["code"]


async def test_answers_that_someone_else_signed(
    servers, browser, pretend, gmail, monkeypatch
):
    one, _ = servers
    me = {"sub": "123", "email": gmail}
    pretend.key = ANOTHER
    assert "error" in await one.code(browser, **me)
    pretend.kid = "unknown"
    asked = pretend.keys_asked
    for _ in range(3):
        assert "error" in await one.code(browser, **me)
    assert pretend.keys_asked == asked  # An unknown key doesn't make it ask each time
    pretend.key, pretend.algorithm, pretend.kid = None, "none", "first"
    assert "error" in await one.code(browser, **me)
    pretend.key, pretend.algorithm = "x" * 64, "HS256"
    assert "error" in await one.code(browser, **me)


async def test_when_it_is_down(servers, browser, pretend, gmail, capsys):
    one, _ = servers
    for answer in (
        httpx.Response(500, text="secret"),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={}),
        httpx.Response(401, json={"error": "invalid_client"}),
    ):
        pretend.answer = answer
        body = await one.code(browser, sub="123", email=gmail)
        assert body["error"] == "server_error"


async def test_another_browser_cannot_finish_it(
    servers, browser, open_browser, pretend, gmail
):
    """Or someone could put a person in an account that isn't of that person."""
    one, _ = servers
    begun = await one.begin(browser, "google")
    came = pretend.log_in(GOOGLE, begun.headers["location"], sub="1", email=gmail)
    stranger = open_browser()
    assert (await one.back(stranger, "google", came)).status_code == 400
    # What the stranger tried didn't end the login of who began it
    assert "code" in answer_of(await one.back(browser, "google", came))
    assert (await one.back(browser, "google", came)).status_code == 400


async def test_the_answer_of_one_is_not_of_the_other(servers, browser, pretend):
    one, _ = servers
    begun = await one.begin(browser, "google")
    came = pretend.log_in(GOOGLE, begun.headers["location"], sub="1", email="a@b.co")
    assert (await one.back(browser, "apple", came)).status_code == 400


async def test_only_to_where_the_app_said(servers, browser):
    one, _ = servers
    for wrong in (
        {"redirect_uri": "https://evil.test"},
        {"redirect_uri": f"{BACK}/../x"},
        {"client_id": "nobody"},
        {"client_id": None},
    ):
        refused = await one.begin(browser, "google", **wrong)
        assert refused.status_code == 400, wrong
        assert "location" not in refused.headers
    for wrong in (
        {"code_challenge": "short"},
        {"code_challenge": None},
        {"code_challenge_method": "plain"},
    ):
        answer = answer_of(await one.begin(browser, "google", **wrong))
        assert answer["error"] == "invalid_request"
    assert (await one.begin(browser, "facebook")).status_code == 404


async def test_codes(servers, browser, gmail, open_browser):
    one, two = servers
    me = {"sub": "123", "email": gmail}
    for wrong in (
        {"code": "x" * 43},
        {"code_verifier": "y" * 43},
        {"redirect_uri": "https://evil.test"},
    ):
        body = {**await one.code(browser, **me), **wrong}
        answer = await one.ask("POST", "/auth/external/open", json=body)
        assert answer.status_code == 400, wrong
    # Of another app
    body = await one.code(browser, **me)
    answer = await two.ask("POST", "/auth/external/open", json=body)
    assert answer.status_code == 400
    # It doesn't open what the codes of ARTA open
    body = await one.code(browser, **me)
    given = await one.site.exchange(open_browser(origin=None), body["code"])
    assert given.status_code in (400, 401)
    # And of many at the same time, only one
    body = await one.code(browser, **me)
    many = await asyncio.gather(
        *(one.ask("POST", "/auth/external/open", json=body) for _ in range(5))
    )
    assert sorted(answer.status_code for answer in many) == [200] + [400] * 4


async def test_turned_off(servers, browser, gmail, monkeypatch):
    one, _ = servers
    body = await one.code(browser, sub="123", email=gmail)
    async with db(commit_on_exit=True):
        await AppService.set_methods(one.site.slug, ["password", "apple"])
    answer = await one.ask("POST", "/auth/external/open", json=body)
    assert answer.status_code == 403
    assert (await one.begin(browser, "google")).status_code == 400
    assert (await one.begin(browser, "github")).status_code == 400
    monkeypatch.setattr(Config.PROVIDERS, "APPLE_PRIVATE_KEY", "", raising=False)
    there = answer_of(await one.begin(browser, "apple"))
    assert there["error"] == "temporarily_unavailable"
    monkeypatch.setattr(Config.PROVIDERS, "APPLE_PRIVATE_KEY", "wrong", raising=False)
    assert (await one.code(browser, "apple", sub="1"))["error"] == "server_error"


async def test_connecting_from_inside(servers, browser, gmail):
    one, _ = servers
    await one.register(gmail, NEW_PASSWORD)
    token = await one.token(gmail, NEW_PASSWORD)
    me = {"sub": "77", "email": f"other-{gmail}"}
    # A stolen login isn't enough to leave another door open
    opened = (await one.open(browser, token=token, **me)).json()
    assert (opened["missing"], opened["email"]) == ("password", gmail)
    done = await one.go_on("connect", ticket=opened["ticket"], password=NEW_PASSWORD)
    assert done.status_code == 200
    # Google and Apple can both open the same account
    token = done.json()["access_token"]
    opened = (await one.open(browser, "apple", token, sub="78")).json()
    done = await one.go_on("connect", ticket=opened["ticket"], password=NEW_PASSWORD)
    token = done.json()["access_token"]
    shown = (await one.ask("GET", "/auth/external", token)).json()
    assert shown["providers"] == ["apple", "google"]


async def test_what_the_app_shows(servers, monkeypatch):
    one, _ = servers
    monkeypatch.setattr(Config, "ARTA_SITE_URL", "https://site.test")
    assert (await one.ask("GET", "/auth/methods")).json() == {
        "methods": ["password", "google", "github", "apple"],
        "google": {
            "authorize_url": "https://site.test/external/google",
            "client_id": one.site.slug,
        },
        "apple": {
            "authorize_url": "https://site.test/external/apple",
            "client_id": one.site.slug,
        },
        "github": {
            "authorize_url": "https://site.test/external/github",
            "client_id": one.site.slug,
        },
    }


async def test_the_cookie_comes_back_with_the_form_of_apple(
    servers, browser, monkeypatch
):
    one, _ = servers
    monkeypatch.setattr(external, "IS_SECURE", True)
    cookie = (await one.begin(browser, "apple")).headers["set-cookie"]
    assert "SameSite=none" in cookie and "Secure" in cookie and "HttpOnly" in cookie
    cookie = (await one.begin(browser, "google")).headers["set-cookie"]
    assert "SameSite=lax" in cookie and "Secure" in cookie


async def test_other_forms_still_have_to_come_from_the_site(browser):
    headers = {"Origin": "https://appleid.apple.com"}
    for path in (
        "/login",
        "/external/apple",
        "/external/google/callback",
        "/external/github/callback",
    ):
        answer = await browser.post(path, data={}, headers=headers)
        assert answer.status_code == 403, path


async def test_beginning_too_many(servers, browser, monkeypatch):
    one, _ = servers
    monkeypatch.setattr(rate_limits.SITE_TRIES, "times", 2)
    answers = [await one.begin(browser, "google") for _ in range(3)]
    assert [answer.status_code for answer in answers] == [303, 303, 429]
    assert "Too many attempts" in answers[2].text


@pytest.mark.parametrize("where", ["google", "apple"])
async def test_the_rules_of_who_gets_in_hold_here_too(servers, browser, gmail, where):
    one, _ = servers
    who = {"sub": f"rules-{where}", "email": gmail}

    async def why() -> str:
        answer = await one.open(browser, where, **who)
        assert answer.status_code == 403, answer.text
        return answer.json()["detail"][0]["type"]

    await set_rules(one, who_registers="nobody")
    assert await why() == "registration_closed"
    await set_rules(one, who_registers="list", allowed_emails=["a@example.com"])
    assert await why() == "not_invited"
    await set_rules(one, allowed_emails=[gmail])
    ticket = (await one.open(browser, where, **who)).json()["ticket"]
    await set_rules(one, max_accounts=0)
    full = await one.go_on("create", ticket=ticket)
    assert full.json()["detail"][0]["type"] == "accounts_full"
    # Who already has an account goes on, unless only the list can log in
    await set_rules(one, max_accounts=None)
    await one.enter(browser, where, **who)
    await set_rules(one, who_registers="nobody")
    back = await one.open(browser, where, **who)
    assert back.json()["access_token"]
    await set_rules(one, who_enters="list", allowed_emails=["a@example.com"])
    assert await why() == "not_allowed"
