"""Confirming the email and choosing a new password, up to the links in the emails."""

import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from loguru import logger
from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import create_async_engine

from src.configs.envs import Config
from src.services import email_link_service
from src.utils import rate_limits

pytestmark = pytest.mark.anyio

PASSWORD = "First-password-1!"
NEW_PASSWORD = "Second-password-2!"


class Outbox:
    """In the place of ARTA.Notifications."""

    def __init__(self):
        self.emails = []
        self.status = 200
        self.is_down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url == "http://notifications/health":
            if self.is_down:
                raise httpx.ConnectError("no")
            return httpx.Response(200, json=None)
        assert request.url == "http://notifications/emails"
        assert request.headers["API-KEY"] == "the-key"
        if self.status == 200:
            self.emails.append(json.loads(request.content))
        return httpx.Response(self.status, json={})

    def token(self, template: str) -> str:
        links = [e["link"] for e in self.emails if e["template"] == template]
        page, token = links[-1].split("#token=")
        assert page == f"http://app/{template}"
        return token


@pytest.fixture
def outbox(monkeypatch):
    settings = Config.NOTIFICATIONS
    monkeypatch.setattr(settings, "URL", "http://notifications")
    monkeypatch.setattr(settings, "API_KEY", "the-key")
    monkeypatch.setattr(settings, "APP_URL", "http://app")
    monkeypatch.setattr(email_link_service, "ANSWER_AFTER_SECONDS", 0.5)
    for limit in (rate_limits.LOGIN, rate_limits.RESET, rate_limits.CONFIRMATION):
        # Each test counts from zero
        monkeypatch.setattr(limit, "name", uuid4().hex)
    outbox = Outbox()
    monkeypatch.setattr(
        httpx, "AsyncHTTPTransport", lambda **_: httpx.MockTransport(outbox)
    )
    return outbox


async def register(client, **options) -> str:
    email = f"{uuid4().hex}@example.com"
    body = {"name": "Ana Souza", "email": email, "password": PASSWORD, **options}
    response = await client.post("/user/register", json=body)
    assert response.status_code == 200, response.text
    return email


async def log_in(client, email, password=PASSWORD):
    body = {"username": email, "password": password}
    response = await client.post("/auth/token", data=body)
    if response.status_code != 200:
        return None
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def is_confirmed(client, session) -> bool:
    return (await client.get("/user/me", headers=session)).json()["is_email_confirmed"]


async def run_sql(sql, **values):
    engine = create_async_engine(Config.DATABASE.DB_URL, poolclass=NullPool)
    async with engine.begin() as connection:
        result = await connection.execute(text(sql), values)
        rows = result.all() if result.returns_rows else []
    await engine.dispose()
    return rows


def reset(client, token, password=NEW_PASSWORD):
    body = {"token": token, "password": password}
    return client.post("/auth/password-reset/confirm", json=body)


def ask_reset(client, email):
    return client.post("/auth/password-reset", json={"email": email})


def confirm(client, token):
    return client.post("/auth/email-confirmation/confirm", json={"token": token})


async def test_confirm(client, outbox):
    email = await register(client)
    session = await log_in(client, email)
    assert not await is_confirmed(client, session)
    [sent] = outbox.emails
    assert (sent["to"], sent["name"], sent["expires_in_minutes"]) == (
        email,
        "Ana Souza",
        1440,
    )

    token = outbox.token("confirm-email")
    assert (await confirm(client, token)).status_code == 204
    assert await is_confirmed(client, session)
    # Only once
    assert (await confirm(client, token)).status_code == 400
    # And there is nothing else to send
    response = await client.post("/auth/email-confirmation", headers=session)
    assert response.status_code == 204
    assert len(outbox.emails) == 1


async def test_another_link_cancels_the_previous(client, outbox):
    session = await log_in(client, await register(client))
    first = outbox.token("confirm-email")
    await client.post("/auth/email-confirmation", headers=session)
    second = outbox.token("confirm-email")
    assert first != second
    assert (await confirm(client, first)).status_code == 400
    assert (await confirm(client, second)).status_code == 204


async def test_reset(client, outbox):
    email = await register(client)
    session = await log_in(client, email)
    assert (await ask_reset(client, email.upper())).status_code == 204
    token = outbox.token("reset-password")

    # A bad password doesn't waste the link
    refused = await reset(client, token, "short")
    assert refused.status_code == 422
    assert (await reset(client, token)).status_code == 204

    assert (await client.get("/user/me", headers=session)).status_code == 401
    assert await log_in(client, email) is None
    session = await log_in(client, email, NEW_PASSWORD)
    # Who opened the link has the email
    assert await is_confirmed(client, session)
    assert (await reset(client, token)).status_code == 400
    assert outbox.emails[-1]["template"] == "password-changed"
    assert outbox.emails[-1]["link"] == "http://app/forgot-password"


async def test_only_one_can_use_a_link(client, outbox):
    email = await register(client)
    await ask_reset(client, email)
    token = outbox.token("reset-password")
    answers = await asyncio.gather(*(reset(client, token) for _ in range(20)))
    assert sorted(answer.status_code for answer in answers) == [204] + [400] * 19


async def test_a_link_is_for_one_thing(client, outbox):
    email = await register(client)
    await ask_reset(client, email)
    assert (await reset(client, outbox.token("confirm-email"))).status_code == 400
    assert (await confirm(client, outbox.token("reset-password"))).status_code == 400


async def test_old_links_do_not_work(client, outbox):
    email = await register(client)
    await ask_reset(client, email)
    await run_sql(
        "UPDATE email_tokens SET expires_at = now() - interval '1 second' "
        "WHERE user_id = (SELECT id FROM users WHERE email = :email)",
        email=email,
    )
    assert (await reset(client, outbox.token("reset-password"))).status_code == 400


async def test_nobody_learns_who_has_an_account(client, outbox):
    email = await register(client)
    blocked = await register(client)
    await run_sql(
        "UPDATE users SET is_blocked = true WHERE email = :email", email=blocked
    )
    outbox.emails.clear()

    async def ask(address):
        started = asyncio.get_running_loop().time()
        response = await ask_reset(client, address)
        took = asyncio.get_running_loop().time() - started
        return response.status_code, response.content, round(took, 1)

    known = await ask(email)
    assert known[:2] == (204, b"")
    assert await ask("nobody@example.com") == known
    assert await ask(blocked) == known
    assert [sent["to"] for sent in outbox.emails] == [email]
    outbox.status = 502
    assert (await ask(email))[:2] == known[:2]


async def test_asking_too_much(client, outbox):
    answers = [await ask_reset(client, "someone@example.com") for _ in range(6)]
    assert [answer.status_code for answer in answers] == [204] * 5 + [429]


@pytest.mark.parametrize(("status", "is_sent"), [(200, True), (502, False)])
async def test_a_new_account_says_if_the_email_went(client, outbox, status, is_sent):
    outbox.status = status
    body = {"name": "Ana Souza", "email": f"{uuid4().hex}@example.com"}
    body["password"] = PASSWORD
    created = (await client.post("/user/register", json=body)).json()
    assert created["is_email_sent"] is is_sent
    body |= {"email": f"{uuid4().hex}@example.com", "send_email": False}
    created = (await client.post("/user/register", json=body)).json()
    assert created["is_email_sent"] is None


async def test_a_service_that_is_down_is_said_to_everyone(client, outbox):
    """And the same with and without an account, or it would say who has one."""
    email = await register(client)
    outbox.is_down = True
    answers = [
        await ask_reset(client, address) for address in (email, "nobody@example.com")
    ]
    assert [answer.status_code for answer in answers] == [503, 503]
    assert answers[0].json() == answers[1].json()
    assert answers[0].json()["detail"][0]["type"] == "email_not_sent"
    # What fails only for who has an account isn't said
    outbox.is_down, outbox.status = False, 502
    assert (await ask_reset(client, email)).status_code == 204


async def test_accounts_work_when_the_email_fails(client, outbox):
    outbox.status = 502
    session = await log_in(client, await register(client))
    failed = await client.post("/auth/email-confirmation", headers=session)
    assert failed.status_code == 503
    assert failed.json()["detail"][0]["type"] == "email_not_sent"
    outbox.status = 200
    sent = await client.post("/auth/email-confirmation", headers=session)
    assert sent.status_code == 204
    token = outbox.token("confirm-email")
    assert (await confirm(client, token)).status_code == 204


@pytest.fixture
def waits(monkeypatch):
    monkeypatch.setattr(Config, "EMAIL_WAIT_SECONDS", 60)


async def test_a_minute_between_two_confirmations(client, outbox, waits):
    session = await log_in(client, await register(client))
    # The first one was the one of the new account
    for _ in range(7):
        early = await client.post("/auth/email-confirmation", headers=session)
        assert early.status_code == 429
        assert early.json()["detail"][0]["type"] == "email_too_soon"
        assert 50 < int(early.headers["Retry-After"]) <= 60
    assert len(outbox.emails) == 1
    # Pressing too early didn't spend the ones of the hour
    user_id = (await client.get("/user/me", headers=session)).json()["id"]
    await rate_limits.end_wait(rate_limits.CONFIRMATION, str(user_id))
    again = await client.post("/auth/email-confirmation", headers=session)
    assert again.status_code == 204 and len(outbox.emails) == 2


async def test_no_wait_after_an_email_that_failed(client, outbox, waits):
    outbox.status = 502
    session = await log_in(client, await register(client))
    for _ in range(2):
        failed = await client.post("/auth/email-confirmation", headers=session)
        assert failed.status_code == 503
    outbox.status = 200
    sent = await client.post("/auth/email-confirmation", headers=session)
    assert sent.status_code == 204
    early = await client.post("/auth/email-confirmation", headers=session)
    assert early.status_code == 429


async def test_a_minute_between_two_new_passwords(client, outbox, waits):
    email = await register(client)
    # The one about the new account is another kind. And it says the same with no account
    for one in (email, "nobody-" + email):
        assert (await ask_reset(client, one)).status_code == 204
        early = await ask_reset(client, one)
        assert early.status_code == 429
        assert early.json()["detail"][0]["type"] == "email_too_soon"
    assert len(outbox.emails) == 2


async def test_no_wait_for_a_new_password_while_the_emails_are_down(
    client, outbox, waits
):
    email = await register(client)
    outbox.is_down = True
    for _ in range(2):
        assert (await ask_reset(client, email)).status_code == 503
    outbox.is_down = False
    assert (await ask_reset(client, email)).status_code == 204


async def test_registering_without_an_email(client, outbox):
    session = await log_in(client, await register(client, send_email=False))
    assert outbox.emails == []
    assert not await is_confirmed(client, session)
    # It can ask for one later
    await client.post("/auth/email-confirmation", headers=session)
    assert (await confirm(client, outbox.token("confirm-email"))).status_code == 204
    assert await is_confirmed(client, session)


async def test_a_new_address_has_to_be_confirmed(client, outbox):
    email = await register(client)
    session = await log_in(client, email)
    await confirm(client, outbox.token("confirm-email"))
    await ask_reset(client, email)
    user = (await client.get("/user/me", headers=session)).json()
    other = f"{uuid4().hex}@example.com"
    body = {"name": "Ana Souza", "email": other, "password": PASSWORD}
    body["current_password"] = PASSWORD
    await client.put(f"/user/{user['id']}", json=body, headers=session)
    assert not await is_confirmed(client, await log_in(client, other))
    # The old address has no power over the account anymore
    assert (await reset(client, outbox.token("reset-password"))).status_code == 400


async def test_without_the_service_accounts_work(client):
    assert not Config.NOTIFICATIONS.URL
    session = await log_in(client, await register(client))
    # Nobody showed that the address is theirs, so it can't count as confirmed later
    assert not await is_confirmed(client, session)
    assert (await ask_reset(client, "nobody@example.com")).status_code == 503


async def test_secrets_stay_out_of_the_log_and_the_database(client, outbox, capfd):
    lines = []
    sink = logger.add(lines.append, level="DEBUG")
    email = await register(client)
    await ask_reset(client, email)
    token = outbox.token("reset-password")
    [(saved,)] = await run_sql(
        "SELECT token_hash FROM email_tokens WHERE purpose = 'reset' AND "
        "user_id = (SELECT id FROM users WHERE email = :email)",
        email=email,
    )
    assert saved != token
    await reset(client, token, "refused")
    await reset(client, token)
    logger.remove(sink)
    output = "".join(lines) + "".join(capfd.readouterr())
    assert "Email reset-password sent" in output
    for secret in (token, "refused", NEW_PASSWORD, PASSWORD):
        assert secret not in output


async def test_a_project_of_the_settings_speaks_for_itself(client, outbox):
    await register(client)
    assert "app" not in outbox.emails[0]
