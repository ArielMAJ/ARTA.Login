"""The email about each new account."""

from uuid import uuid4

import httpx
import pytest

from src.configs.envs import Config
from src.entrypoints import alerts
from src.languages import LANGUAGES
from src.services import owner_service, signup_service
from src.services.notification_service import NotificationService
from tests.e2e.entrypoints.test_projects import Caller, apps, database, office
from tests.e2e.site.test_external import person, servers
from tests.e2e.site.test_site import (
    NEW_PASSWORD,
    PASSWORD,
    browser,
    email,
    open_browser,
    outbox,
    sign_up,
)

__all__ = [
    "apps",
    "browser",
    "database",
    "email",
    "office",
    "open_browser",
    "outbox",
    "person",
    "servers",
]
pytestmark = pytest.mark.anyio
ANDROID = (
    "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/140.0 Mobile Safari/537.36"
)
WHAT = {name: field for field, name in LANGUAGES["en"]["fields"].items()}
PERSON = {
    "X-Person-IP": "203.0.113.7",
    "X-Person-Location": "S%C3%A3o%20Paulo%2C%20SP%2C%20BR",
    "X-Person-Device": ANDROID.replace(" ", "%20"),
}


@pytest.fixture
def told(monkeypatch):
    """The emails about accounts. The ones for the people aren't sent."""
    emails: list[dict] = []

    async def send(url, body, headers):
        assert (url, headers) == ("http://mail/reports", {"API-KEY": "key"})
        # Another address would be refused there
        assert "to" not in body
        [part] = body["parts"]
        emails.append({**body, **{WHAT[row]: value for row, value in part["rows"]}})
        return httpx.Response(200)

    monkeypatch.setattr(owner_service, "_post", send)
    # A switch of only this test
    switch = uuid4().hex
    for module in (signup_service, alerts):
        monkeypatch.setattr(module, "SIGNUP_EMAILS", switch)
    monkeypatch.setattr(NotificationService, "settings_of", lambda _: None)
    monkeypatch.setattr(Config.NOTIFICATIONS, "URL", "http://mail")
    monkeypatch.setattr(Config.NOTIFICATIONS, "API_KEY", "key")
    monkeypatch.setattr(Config.NOTIFICATIONS, "BYPASS_SECRET", "")
    return emails


async def register(server, email, headers=PERSON):
    return await server.client.post(
        "/user/register",
        json={"name": "Ana Souza", "email": email, "password": PASSWORD},
        headers={**server.key, "Accept-Language": "pt-BR", **headers},
    )


async def test_an_account_with_a_password(servers, email, told):
    assert (await register(servers[0], email)).status_code == 200
    [sent] = told
    assert sent["subject"] == sent["title"] == "New account in One"
    assert sent["sender"] == "ARTA SSO"
    assert sent["text"] == "Ana Souza just registered."
    assert sent["parts"][0]["title"] == "Ana Souza"
    assert sent["idempotency_key"].startswith("signup:")
    assert {key: sent[key] for key in WHAT.values() if key != "limit"} == {
        "email": email,
        "app": "One",
        "method": "Email and password of the app",
        "linked": "None",
        "other_apps": "None",
        "confirmed": "Not yet",
        "location": "São Paulo, SP, BR",
        "ip": "203.0.113.7",
        "device": "Chrome, Android",
        "language": "pt-BR",
    }


async def test_what_the_app_doesnt_say_isnt_known(servers, email, told):
    await register(servers[0], email, {})
    assert {told[0][key] for key in ("ip", "location", "device")} == {"Not known"}


async def test_only_new_accounts_are_told(servers, person, email, told):
    # The ARTA one, of `person`, came before `told`
    one, two = servers
    ticket = (await one.open(person)).json()["ticket"]
    assert told == []
    await one.go_on("create", ticket=ticket)
    [first] = told
    assert (first["method"], first["linked"]) == ("ARTA account", "ARTA account")
    assert (first["other_apps"], first["confirmed"]) == ("ARTA account", "Yes")
    await one.open(person)
    # In the other app it had a password, and connecting it isn't a new account
    await two.register(email, NEW_PASSWORD)
    ticket = (await two.open(person)).json()["ticket"]
    await two.go_on("connect", ticket=ticket, password=NEW_PASSWORD)
    assert [sent["app"] for sent in told] == ["One", "Two"]
    assert told[1]["other_apps"] == "ARTA account, One"


async def test_the_site_of_the_arta_account(browser, email, told, monkeypatch):
    monkeypatch.setitem(browser.headers, "User-Agent", ANDROID)
    monkeypatch.setitem(browser.headers, "X-Vercel-IP-City", "S%C3%A3o%20Paulo")
    monkeypatch.setitem(browser.headers, "X-Vercel-IP-Country", "BR")
    # Only the server of an app can say this
    monkeypatch.setitem(browser.headers, "X-Person-IP", "1.1.1.1")
    await sign_up(browser, email)
    [sent] = told
    assert sent["subject"] == "New account in ARTA account"
    assert (sent["location"], sent["device"]) == ("São Paulo, BR", "Chrome, Android")
    assert sent["ip"] != "1.1.1.1"


async def test_the_backoffice_turns_them_on_and_off(servers, office, email, told):
    async def turn(is_on):
        given = {"signups": is_on, "by": "arta:ada"}
        return await office.ask("PUT", "/alerts", json=given)

    assert (await turn(False)).json()["signups"] is False
    assert (await office.ask("GET", "/alerts")).json()["signups"] is False
    assert (await register(servers[0], email)).status_code == 200
    assert told == []
    assert (await turn(True)).json()["signups"] is True
    await register(servers[1], email)
    assert len(told) == 1


async def test_only_the_backoffice_changes_it(servers, office):
    given = {"signups": False, "by": "arta:ada"}
    for caller in (Caller(office.client), Caller(office.client, "wrong")):
        for method in ("GET", "PUT"):
            answer = await caller.ask(method, "/alerts", json=given)
            assert answer.status_code == 403
    answer = await servers[0].client.put("/alerts", json=given, headers=servers[0].key)
    assert answer.status_code == 403
    wrong = await office.ask("PUT", "/alerts", json={"signups": "maybe", "by": "x"})
    assert wrong.status_code == 422


async def test_a_refused_account_isnt_told(servers, email, told):
    await register(servers[0], email)
    assert (await register(servers[0], email)).status_code >= 400
    assert len(told) == 1


@pytest.mark.parametrize("answer", [httpx.ConnectError("no"), httpx.Response(500)])
async def test_the_account_is_created_when_telling_fails(
    servers, email, told, monkeypatch, answer
):
    async def fail(*_):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(owner_service, "_post", fail)
    assert (await register(servers[0], email)).status_code == 200
    assert await servers[0].token(email)
