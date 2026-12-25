"""How long a login works, and what ends it."""

from uuid import uuid4

import pytest

from src.configs.envs import Config
from src.configs.projects import ONLY_ONE, Project, hash_key
from src.utils import redis_client
from tests.e2e.entrypoints.test_attacks import (
    PASSWORD,
    change,
    log_in,
    me,
    register,
    session_of,
)

pytestmark = pytest.mark.anyio


def redis():
    return redis_client.client()


def key(user: dict) -> str:
    return f"login:session:default:{user['id']}"


async def test_a_new_login_ends_the_one_before(client):
    user = await register(client)
    old = await session_of(client, user["email"])
    new = await session_of(client, user["email"])
    response = await client.get("/user/me", headers=old)
    assert response.status_code == 401
    assert response.json()["detail"][0]["type"] == "replaced"
    assert await me(client, new) == 200


async def test_logging_out_ends_it_for_every_copy(client):
    user = await register(client)
    session = await session_of(client, user["email"])
    assert (await client.post("/auth/logout", headers=session)).status_code == 204
    response = await client.get("/user/me", headers=session)
    assert response.status_code == 401
    assert "type" not in response.json()["detail"][0]


async def test_an_old_token_cannot_end_a_new_login(client):
    user = await register(client)
    old = await session_of(client, user["email"])
    new = await session_of(client, user["email"])
    assert (await client.post("/auth/logout", headers=old)).status_code == 401
    assert await me(client, new) == 200


async def test_using_it_keeps_it_going_and_leaving_it_ends_it(client):
    user = await register(client)
    session = await session_of(client, user["email"])
    redis().expire(key(user), 5)
    assert await me(client, session) == 200
    assert redis().ttl(key(user)) > ONLY_ONE.idle_minutes * 60 - 5
    redis().delete(key(user))
    # And asking again doesn't bring it back
    assert await me(client, session) == 401
    assert await me(client, session) == 401
    assert not redis().exists(key(user))


async def test_a_wrong_password_does_not_end_the_login(client):
    user = await register(client)
    session = await session_of(client, user["email"])
    assert (await log_in(client, user["email"], "wrong")).status_code == 401
    assert await me(client, session) == 200


async def test_deleting_the_account_needs_the_password(client):
    user = await register(client)
    session = await session_of(client, user["email"])
    path = f"/user/{user['id']}"
    for body in (None, {}, {"current_password": "Wrong#123"}):
        response = await client.request("DELETE", path, json=body, headers=session)
        assert response.status_code == 403
    assert await me(client, session) == 200
    response = await client.request(
        "DELETE", path, json={"current_password": PASSWORD}, headers=session
    )
    assert response.status_code == 200
    assert await me(client, session) == 401
    assert (await log_in(client, user["email"])).status_code == 401


async def test_without_redis_nobody_gets_in(client, monkeypatch):
    user = await register(client)
    session = await session_of(client, user["email"])
    redis_client.client.cache_clear()
    monkeypatch.setattr(Config.AUTH, "REDIS_URL", "redis://127.0.0.1:1")
    try:
        assert (await log_in(client, user["email"])).status_code == 503
        assert await me(client, session) == 503
        assert (await client.get("/ready")).status_code == 503
        assert (await client.get("/health")).status_code == 200
    finally:
        redis_client.client.cache_clear()


async def test_ready(client):
    response = await client.get("/ready")
    assert response.json() == {"database": True, "sessions": True}


async def test_common_passwords_are_refused_when_changing_too(client):
    user = await register(client)
    session = await session_of(client, user["email"])
    body = change(user, password="P@ssw0rd!", current_password=PASSWORD)
    response = await client.put(f"/user/{user['id']}", json=body, headers=session)
    assert response.status_code == 422
    body = {"name": "Ana Souza", "email": f"{uuid4().hex}@example.com"}
    response = await client.post(
        "/user/register", json={**body, "password": "Qwerty123!"}
    )
    assert "too common" in response.json()["detail"][0]["msg"]


@pytest.fixture
def projects(monkeypatch):
    monkeypatch.setattr(
        Config,
        "PROJECTS",
        (
            Project(id="one", keys_sha256=[hash_key("key-one")]),
            Project(id="many", keys_sha256=[hash_key("key-many")], one_login=False),
        ),
    )


async def log_in_to(client, project: str, email: str) -> dict:
    key = {"API-KEY": f"key-{project}"}
    data = {"username": email, "password": PASSWORD}
    response = await client.post("/auth/token", data=data, headers=key)
    assert response.status_code == 200
    return {**key, "Authorization": f"Bearer {response.json()['access_token']}"}


async def test_each_project_has_its_logins(client, projects):
    client.headers["API-KEY"] = "key-one"
    user = await register(client)
    del client.headers["API-KEY"]
    one = await log_in_to(client, "one", user["email"])
    many = [await log_in_to(client, "many", user["email"]) for _ in range(2)]
    # Nobody ended the login of another project, and this one allows many
    for session in (one, *many):
        assert await me(client, session) == 200
    # Logging out of one leaves the others
    assert (await client.post("/auth/logout", headers=many[0])).status_code == 204
    assert [await me(client, s) for s in (*many, one)] == [401, 200, 200]
    # The token of one project doesn't open another
    assert await me(client, {**one, "API-KEY": "key-many"}) == 401


async def test_nobody_asks_without_a_project(client, projects):
    for headers in ({}, {"API-KEY": ""}, {"API-KEY": "wrong"}):
        response = await client.post(
            "/auth/token", data={"username": "a@b.co", "password": "x"}, headers=headers
        )
        assert response.status_code == 403
        assert (await client.get("/user/me", headers=headers)).status_code != 200
    assert (await client.get("/health")).status_code == 200


async def test_a_new_password_ends_the_logins_of_every_project(client, projects):
    client.headers["API-KEY"] = "key-one"
    user = await register(client)
    del client.headers["API-KEY"]
    one = await log_in_to(client, "one", user["email"])
    many = await log_in_to(client, "many", user["email"])
    body = change(user, password="An0ther#one", current_password=PASSWORD)
    response = await client.put(f"/user/{user['id']}", json=body, headers=one)
    assert response.status_code == 200
    assert [await me(client, s) for s in (one, many)] == [401, 401]
