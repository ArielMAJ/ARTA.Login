"""What ARTA.Notifications is told about each new account."""

import httpx
import pytest

from src.configs.envs import Config
from src.services import signup_service
from src.services.notification_service import NotificationService
from src.utils.visitors import device_of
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

__all__ = ["browser", "email", "open_browser", "outbox", "person", "servers"]
pytestmark = pytest.mark.anyio
ANDROID = (
    "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/140.0 Mobile Safari/537.36"
)
PERSON = {
    "X-Person-IP": "203.0.113.7",
    "X-Person-Location": "S%C3%A3o%20Paulo%2C%20SP%2C%20BR",
    "X-Person-Device": ANDROID.replace(" ", "%20"),
}


@pytest.fixture
def told(monkeypatch):
    """The accounts that were told. The emails for the people aren't sent."""
    accounts: list[dict] = []

    async def send(url, body, headers):
        assert (url, headers) == ("http://notifications/signups", {"API-KEY": "key"})
        accounts.append(body)
        return httpx.Response(200)

    monkeypatch.setattr(signup_service, "_send", send)
    monkeypatch.setattr(NotificationService, "settings_of", lambda _: None)
    monkeypatch.setattr(Config.NOTIFICATIONS, "URL", "http://notifications")
    monkeypatch.setattr(Config.NOTIFICATIONS, "API_KEY", "key")
    monkeypatch.setattr(Config.NOTIFICATIONS, "BYPASS_SECRET", "")
    return accounts


async def register(server, email, headers=PERSON):
    return await server.client.post(
        "/user/register",
        json={"name": "Ana Souza", "email": email, "password": PASSWORD},
        headers={**server.key, "Accept-Language": "pt-BR", **headers},
    )


async def test_an_account_with_a_password(servers, email, told):
    assert (await register(servers[0], email)).status_code == 200
    [account] = told
    number, app = account.pop("account"), account.pop("app")
    assert number and app.startswith("one-")
    assert account == {
        "app_name": "One",
        "name": "Ana Souza",
        "email": email,
        "method": "password",
        "linked": [],
        "other_apps": [],
        "is_email_confirmed": False,
        "language": "pt-BR",
        "ip": "203.0.113.7",
        "location": "São Paulo, SP, BR",
        "device": "Chrome, Android",
    }


async def test_what_the_app_doesnt_say_isnt_known(servers, email, told):
    await register(servers[0], email, {})
    assert (told[0]["ip"], told[0]["location"], told[0]["device"]) == (None,) * 3


async def test_an_arta_account_and_the_ones_that_it_opens(servers, person, email, told):
    # The ARTA one, of `person`, came before `told`
    one, two = servers
    ticket = (await one.open(person)).json()["ticket"]
    assert told == []
    await one.go_on("create", ticket=ticket)
    [first] = told
    assert (first["method"], first["linked"]) == ("arta", ["arta"])
    assert (first["other_apps"], first["is_email_confirmed"]) == (
        ["ARTA account"],
        True,
    )
    # Opening it again isn't a new account
    await one.open(person)
    assert len(told) == 1
    # In the other app it had a password, and is connected later
    await two.register(email, NEW_PASSWORD)
    ticket = (await two.open(person)).json()["ticket"]
    await two.go_on("connect", ticket=ticket, password=NEW_PASSWORD)
    before, after = told[1:]
    assert before["account"] == after["account"]
    assert (before["linked"], after["linked"]) == ([], ["arta"])
    assert after["method"] == "password"
    assert after["other_apps"] == ["ARTA account", "One"]


async def test_the_site_of_the_arta_account(browser, email, told, monkeypatch):
    monkeypatch.setitem(browser.headers, "User-Agent", ANDROID)
    monkeypatch.setitem(browser.headers, "X-Vercel-IP-City", "S%C3%A3o%20Paulo")
    monkeypatch.setitem(browser.headers, "X-Vercel-IP-Country", "BR")
    # Only the server of an app can say this
    monkeypatch.setitem(browser.headers, "X-Person-IP", "1.1.1.1")
    await sign_up(browser, email)
    [account] = told
    assert (account["app"], account["app_name"]) == ("arta", "ARTA account")
    assert (account["location"], account["device"]) == (
        "São Paulo, BR",
        "Chrome, Android",
    )
    assert account["ip"] != "1.1.1.1"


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

    monkeypatch.setattr(signup_service, "_send", fail)
    assert (await register(servers[0], email)).status_code == 200
    assert await servers[0].token(email)


@pytest.mark.parametrize(
    ("agent", "device"),
    [
        (ANDROID, "Chrome, Android"),
        (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 26 like Mac OS X) Safari/604",
            "Safari, iPhone",
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0) Chrome/140 Safari/537 Edg/140",
            "Edge, Windows",
        ),
        ("curl/8.9", "curl/8.9"),
        ("", None),
    ],
)
def test_devices(agent, device):
    assert device_of(agent) == device
