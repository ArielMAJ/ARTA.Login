"""The language of each account, and of the emails."""

from uuid import uuid4

import pytest

from src.utils.languages import first_language
from tests.e2e.entrypoints.test_email_links import (
    PASSWORD,
    ask_reset,
    log_in,
    outbox,
    register,
    reset,
)

__all__ = ["outbox"]
pytestmark = pytest.mark.anyio


def using(language):
    return {"Accept-Language": language}


async def register_in(client, language):
    email = f"{uuid4().hex}@example.com"
    body = {"name": "Ana Souza", "email": email, "password": PASSWORD}
    headers = using(language)
    response = await client.post("/user/register", json=body, headers=headers)
    assert response.json()["language"] == language
    return email


async def test_every_email_is_in_the_language_of_the_person(client, outbox):
    email = await register_in(client, "pt-BR")
    session = await log_in(client, email)
    await client.post("/auth/email-confirmation", headers=session)
    # Changing it applies to what is asked now, and nobody logged in changes the account
    body = {"email": email}
    await client.post("/auth/password-reset", json=body, headers=using("es"))
    await ask_reset(client, email)
    await reset(client, outbox.token("reset-password"))
    sent = [(mail["template"], mail["language"]) for mail in outbox.emails]
    assert sent == [
        ("confirm-email", "pt-BR"),
        ("confirm-email", "pt-BR"),
        ("reset-password", "es"),
        ("reset-password", "pt-BR"),
        ("password-changed", "pt-BR"),
    ]


async def test_the_last_language_is_kept(client, outbox):
    session = await log_in(client, await register(client))
    me = await client.get("/user/me", headers=session)
    assert me.json()["language"] is None
    assert "language" not in outbox.emails[0]
    for sent, kept in (("es-MX,es;q=0.9", "es-MX"), ("*", "es-MX"), ("pt-BR", "pt-BR")):
        await client.get("/user/me", headers={**session, **using(sent)})
        me = await client.get("/user/me", headers=session)
        assert me.json()["language"] == kept


async def test_the_languages_of_others(client, outbox):
    ana, bia = await register_in(client, "pt-BR"), await register(client)
    session = await log_in(client, bia)
    asked = {"emails": [ana.upper(), bia, "nobody@example.com"]}
    answer = await client.post("/user/languages", json=asked, headers=session)
    # Someone without a language and someone without an account look the same
    name, domain = ana.upper().split("@")
    assert answer.json()["languages"] == {
        f"{name}@{domain.lower()}": "pt-BR",
        bia: None,
        "nobody@example.com": None,
    }


async def test_only_with_a_login_and_not_too_many(client, outbox):
    asked = {"emails": ["ana@example.com"]}
    assert (await client.post("/user/languages", json=asked)).status_code == 401
    session = await log_in(client, await register(client))
    asked = {"emails": ["ana@example.com"] * 51}
    answer = await client.post("/user/languages", json=asked, headers=session)
    assert answer.status_code == 422


@pytest.mark.parametrize(
    "accepted,language",
    [
        ("pt-BR", "pt-BR"),
        ("es;q=0.8, en", "es"),
        (None, None),
        ("", None),
        ("*", None),
        ("../en", None),
        ("en\0", None),
        ("a" * 40, None),
        ("en" + "-abcdefgh" * 5, None),
    ],
)
def test_reads_what_browsers_send(accepted, language):
    assert first_language(accepted) == language
