"""What someone could try against the logins. See the OWASP lists."""

import statistics
import time
from uuid import uuid4

import bcrypt
import jwt
import pytest

from src.configs.envs import Config
from src.configs.secret_key import is_weak

PASSWORD = "Str0ng#word"
asynchronous = pytest.mark.anyio


async def register(client, email=None, password=PASSWORD, **more) -> dict:
    body = {
        "name": "Ana Souza",
        "email": email or f"{uuid4().hex}@example.com",
        "password": password,
        **more,
    }
    response = await client.post("/user/register", json=body)
    assert response.status_code == 200, response.text
    return response.json()


async def log_in(client, email, password=PASSWORD):
    return await client.post(
        "/auth/token", data={"username": email, "password": password}
    )


async def session_of(client, email, password=PASSWORD) -> dict:
    token = (await log_in(client, email, password)).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def me(client, session) -> int:
    return (await client.get("/user/me", headers=session)).status_code


def change(user: dict, **more) -> dict:
    return {"name": user["name"], "email": user["email"], "password": PASSWORD, **more}


@asynchronous
async def test_a_stolen_session_cannot_take_the_account(client):
    user = await register(client)
    session = await session_of(client, user["email"])
    for body in (change(user), change(user, current_password="Wrong#123")):
        response = await client.put(f"/user/{user['id']}", json=body, headers=session)
        assert response.status_code == 403
    body = change(user, password="An0ther#one", current_password=PASSWORD)
    response = await client.put(f"/user/{user['id']}", json=body, headers=session)
    assert response.status_code == 200
    # Whoever had the old password is out
    assert await me(client, session) == 401
    assert (await log_in(client, user["email"])).status_code == 401
    assert (await log_in(client, user["email"], "An0ther#one")).status_code == 200


@asynchronous
async def test_a_session_does_not_pass_to_who_gets_the_email_later(client):
    user = await register(client)
    session = await session_of(client, user["email"])
    body = change(user, email=f"{uuid4().hex}@example.com", current_password=PASSWORD)
    await client.put(f"/user/{user['id']}", json=body, headers=session)
    await register(client, user["email"])
    assert await me(client, session) == 401


@asynchronous
async def test_nobody_touches_the_account_of_others(client):
    ana, bia = await register(client), await register(client)
    session = await session_of(client, ana["email"])
    path = f"/user/{bia['id']}"
    body = change(bia, current_password=PASSWORD)
    assert (await client.get(path, headers=session)).status_code == 403
    assert (await client.put(path, json=body, headers=session)).status_code == 403
    assert (await client.delete(path, headers=session)).status_code == 403
    assert (await client.get("/user/", headers=session)).status_code == 403


@asynchronous
async def test_nobody_registers_with_more_power(client):
    user = await register(client, id=1, user_type_id=1, is_email_confirmed=True)
    assert user["id"] != 1
    assert not user["is_email_confirmed"]
    session = await session_of(client, user["email"])
    assert (await client.get("/user/", headers=session)).status_code == 403


@asynchronous
async def test_invented_tokens(client):
    user = await register(client)
    token = (await log_in(client, user["email"])).json()["access_token"]
    content = jwt.decode(token, options={"verify_signature": False})
    key = Config.AUTH.SECRET_KEY
    without = lambda name: {k: v for k, v in content.items() if k != name}  # noqa
    for fake in (
        jwt.encode(content, None, algorithm="none"),
        jwt.encode(content, "x" * 32, algorithm="HS256"),
        token.rsplit(".", 1)[0] + ".",
        jwt.encode(without("exp"), key, algorithm="HS256"),
        jwt.encode(without("uid"), key, algorithm="HS256"),
        jwt.encode({**content, "exp": 1}, key, algorithm="HS256"),
        jwt.encode({**content, "ver": 9}, key, algorithm="HS256"),
        jwt.encode({**content, "sub": "other@example.com"}, key, algorithm="HS256"),
    ):
        assert await me(client, {"Authorization": f"Bearer {fake}"}) == 401
    assert await me(client, {"Authorization": f"Bearer {token}"}) == 200


@asynchronous
async def test_the_time_does_not_say_who_has_an_account(client):
    user = await register(client)

    async def seconds(email: str) -> float:
        times = []
        for _ in range(7):
            started = time.perf_counter()
            assert (await log_in(client, email, "wrong")).status_code == 401
            times.append(time.perf_counter() - started)
        return statistics.median(times)

    known, unknown = await seconds(user["email"]), await seconds("nobody@example.com")
    assert 0.5 < known / unknown < 2


@pytest.mark.parametrize(
    "email,password",
    [("a\0b@example.com", "x"), ("a" * 9000, "x"), (None, "x\0y"), (None, "x" * 9000)],
    ids=["null in email", "long email", "null in password", "long password"],
)
@asynchronous
async def test_strange_values_are_only_wrong(client, email, password):
    email = email or (await register(client))["email"]
    assert (await log_in(client, email, password)).status_code == 401


@asynchronous
async def test_the_end_of_a_long_password_matters(client):
    password = "a1#" + "x" * 100
    email = (await register(client, password=password))["email"]
    assert (await log_in(client, email, password[:-1] + "y")).status_code == 401
    assert (await log_in(client, email, password)).status_code == 200


@asynchronous
async def test_old_passwords_still_work_and_get_stronger(client, monkeypatch):
    def old(password: str) -> str:
        return bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode()

    with monkeypatch.context() as patch:
        patch.setattr("src.schemas.user.get_password_hash", old)
        email = (await register(client))["email"]
    made = []
    monkeypatch.setattr(
        "src.services.auth.get_password_hash", lambda p: made.append(p) or old(p)
    )
    assert (await log_in(client, email, "wrong")).status_code == 401
    assert made == []
    assert (await log_in(client, email)).status_code == 200
    assert made == [PASSWORD]


@asynchronous
async def test_what_is_not_for_browsers_stays_closed(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert (await client.get(path)).status_code == 404
    response = await client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers
    large = {"username": "a" * 100_000, "password": "x"}
    response = await client.post("/auth/token", data=large)
    assert response.status_code in (400, 413)


def test_weak_keys_are_recognized():
    assert is_weak(None) and is_weak("short")
    assert not is_weak("k" * 32)
