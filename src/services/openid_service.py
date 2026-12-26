"""
The login of other apps with the ARTA account: OpenID Connect, with the authorization code
and PKCE. The app sends the person here, and receives a code that works once. With it, the
app asks who the person is.
"""

import hmac
import json
import secrets
import time
from base64 import urlsafe_b64encode
from collections.abc import Callable
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any
from urllib.parse import urlencode, urlsplit

from fastapi_async_sqlalchemy import db
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert

from src.configs.envs import Config
from src.configs.projects import LoginMethod, hash_key
from src.database.models.apps import App
from src.database.models.openid import Consent
from src.database.models.users import User
from src.exceptions.http_exceptions import (
    NotLetInException,
    SessionsUnavailableException,
)
from src.services.access_service import AccessService
from src.services.limit_service import Limit, LimitService
from src.services.signing_service import SigningService
from src.utils import redis_client

SCOPES = ("openid", "profile", "email")
FLOW_SECONDS = 24 * 60 * 60
"""As long as the link that confirms an email, which goes back to the app"""
RESUME_SECONDS = 60 * 60
"""After this the app forgot that it was waiting, so the person begins again there"""
CODE_SECONDS = 60
TOKEN_SECONDS = 10 * 60


class Flow(BaseModel):
    """What an app asked, while the person logs in."""

    app_id: int
    app_name: str
    app_url: str
    login_url: str | None = None
    redirect_uri: str
    challenge: str
    scopes: list[str]
    state: str | None = None
    nonce: str | None = None
    prompt: list[str] = []
    max_age: int | None = None
    created_at: int

    @property
    def is_recent(self) -> bool:
        return time.time() - self.created_at < RESUME_SECONDS

    @property
    def answers_to(self) -> str:
        """For the security policy of the pages that end by going there"""
        parts = urlsplit(self.redirect_uri)
        if parts.scheme in ("http", "https"):
            return f"{parts.scheme}://{parts.netloc}"
        return f"{parts.scheme}:"

    def needs_login_after(self) -> int:
        """The login has to be newer than this"""
        if "login" in self.prompt:
            return self.created_at
        if self.max_age is not None:
            return self.created_at - self.max_age
        return 0

    def answer(self, **values: str) -> str:
        """Where the person goes back to. `iss` says who answered (RFC 9207)."""
        if self.state is not None:
            values["state"] = self.state
        query = urlencode({**values, "iss": Config.SITE_URL})
        return f"{self.redirect_uri}{'&' if '?' in self.redirect_uri else '?'}{query}"


class Refused(Exception):
    """With the names of the standard, for the app and not for the person."""

    def __init__(self, error: str, status: int = 400):
        super().__init__(error)
        self.error = error
        self.status = status


async def ask(action: Callable[[Any], Any]) -> Any:
    try:
        return await redis_client.ask(action)
    except redis_client.RedisUnavailable:
        raise SessionsUnavailableException() from None


def place(kind: str, secret: str) -> str:
    return f"login:{kind}:{sha256(secret.encode()).hexdigest()}"


def needs_secret(redirect_uri: str) -> bool:
    """
    A site has a server that keeps a secret. An app in a phone or computer can't keep one,
    and only PKCE protects it (RFC 8252).
    """
    return redirect_uri.startswith("https://")


def is_proof(asked: dict[str, Any], app: App, redirect_uri: str, verifier: str) -> bool:
    """If a code is of this app, and who has it is who began the login."""
    challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=")
    return (
        asked["app"] == app.id
        and asked["redirect_uri"] == redirect_uri
        and hmac.compare_digest(challenge, asked["challenge"].encode())
    )


class OpenIdService:
    @staticmethod
    async def app_of(client_id: str) -> App | None:
        app = await App.get(App.slug == client_id, App.is_active)
        return app if app and LoginMethod.ARTA in app.login_methods else None

    @staticmethod
    async def start(flow: Flow) -> str:
        flow_id = secrets.token_urlsafe(24)
        text = flow.model_dump_json()
        await ask(lambda redis: redis.set(place("flow", flow_id), text, FLOW_SECONDS))
        return flow_id

    @staticmethod
    async def flow_of(flow_id: str) -> Flow | None:
        if not flow_id or len(flow_id) > 64:
            return None
        text = await ask(lambda redis: redis.get(place("flow", flow_id)))
        return Flow.model_validate_json(text) if text else None

    @staticmethod
    async def has_consent(user: User, flow: Flow) -> bool:
        return bool(await Consent.get(user_id=user.id, app_id=flow.app_id))

    @staticmethod
    async def why_not(user: User, flow: Flow) -> str:
        """
        What stops this person from going to the app, or nothing. An app with accounts here
        asks when it opens one, since who already has an account isn't new.
        """
        project = (await App.get_by_id(flow.app_id)).as_project()
        if LoginMethod.PASSWORD in project.login_methods:
            return ""
        try:
            AccessService.require_enter(project, user.email)
            if not await OpenIdService.has_consent(user, flow):
                await AccessService.require_register(project, user.email)
        except NotLetInException as error:
            return error.detail[0]["type"]
        return ""

    @staticmethod
    async def remember_consent(user: User, flow: Flow) -> None:
        now = datetime.now(timezone.utc)
        added = await db.session.execute(
            insert(Consent)
            .values(user_id=user.id, app_id=flow.app_id, created_at=now, updated_at=now)
            .on_conflict_do_nothing()
        )
        if not added.rowcount:
            return
        project = (await App.get_by_id(flow.app_id)).as_project()
        # An app with accounts here tells it when it opens one
        if LoginMethod.PASSWORD not in project.login_methods:
            if await AccessService.is_full(project):
                await LimitService.reached(project, Limit.ACCOUNTS)

    @staticmethod
    async def finish(flow_id: str, flow: Flow, user: User, login_at: int) -> str:
        """Returns where the person goes, with the code. The flow ends, so it is only one."""
        if not await ask(lambda redis: redis.delete(place("flow", flow_id))):
            raise Refused("invalid_request")
        code = secrets.token_urlsafe(32)
        text = json.dumps(
            {
                "app": flow.app_id,
                "user": user.id,
                "version": user.session_version,
                "redirect_uri": flow.redirect_uri,
                "challenge": flow.challenge,
                "scopes": flow.scopes,
                "nonce": flow.nonce,
                "auth_time": login_at,
            }
        )
        await ask(lambda redis: redis.set(place("code", code), text, CODE_SECONDS))
        return flow.answer(code=code)

    @staticmethod
    async def refuse(flow_id: str, flow: Flow, error: str) -> str:
        await ask(lambda redis: redis.delete(place("flow", flow_id)))
        return flow.answer(error=error)

    @staticmethod
    async def authenticate_app(client_id: str, secret: str | None) -> App:
        """Without a secret it only says which one it claims to be."""
        app = await OpenIdService.app_of(client_id)
        if secret is not None:
            owner = await App.get_by_key(hash_key(secret))
            if not app or not owner or owner.id != app.id:
                raise Refused("invalid_client", 401)
        if not app:
            raise Refused("invalid_client", 401)
        return app

    @staticmethod
    async def redeem(
        app: App, has_secret: bool, code: str, redirect_uri: str, verifier: str
    ) -> tuple[User, dict[str, Any]]:
        """Who logged in, and what the app asked. The code doesn't work again."""
        text = await ask(lambda redis: redis.getdel(place("code", code)))
        if not text:
            # Someone has the same code. What it opened stops working too
            opened = await ask(lambda redis: redis.getdel(place("used", code)))
            if opened:
                await ask(lambda redis: redis.delete(opened))
            raise Refused("invalid_grant")
        asked = json.loads(text)
        if not is_proof(asked, app, redirect_uri, verifier):
            raise Refused("invalid_grant")
        if needs_secret(redirect_uri) and not has_secret:
            raise Refused("invalid_client", 401)
        user = await OpenIdService._person(asked)
        if not user:
            raise Refused("invalid_grant")
        return user, asked

    @staticmethod
    async def exchange(
        app: App, has_secret: bool, code: str, redirect_uri: str, verifier: str
    ) -> dict[str, Any]:
        user, asked = await OpenIdService.redeem(
            app, has_secret, code, redirect_uri, verifier
        )
        token = secrets.token_urlsafe(32)
        opened = place("access", token)
        kept = json.dumps({key: asked[key] for key in ("user", "version", "scopes")})
        await ask(lambda redis: redis.set(opened, kept, TOKEN_SECONDS))
        await ask(lambda redis: redis.set(place("used", code), opened, TOKEN_SECONDS))
        now = int(time.time())
        claims = {
            "iss": Config.SITE_URL,
            "aud": app.slug,
            "iat": now,
            "exp": now + TOKEN_SECONDS,
            "auth_time": asked["auth_time"],
            **OpenIdService._who(user, asked["scopes"]),
        }
        if asked["nonce"] is not None:
            claims["nonce"] = asked["nonce"]
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": TOKEN_SECONDS,
            "scope": " ".join(asked["scopes"]),
            "id_token": await SigningService.sign(claims),
        }

    @staticmethod
    async def person_of(token: str) -> dict[str, Any]:
        text = await ask(lambda redis: redis.get(place("access", token)))
        user = await OpenIdService._person(json.loads(text)) if text else None
        if not user:
            raise Refused("invalid_token", 401)
        return OpenIdService._who(user, json.loads(text)["scopes"])

    @staticmethod
    async def _person(asked: dict[str, Any]) -> User | None:
        """If the account still exists, with the same password as when it logged in."""
        user = await User.get_by_id(asked["user"])
        works = (
            user
            and user.app_id is None
            and user.can_enter
            and user.session_version == asked["version"]
        )
        return user if works else None

    @staticmethod
    def _who(user: User, scopes: list[str]) -> dict[str, Any]:
        who: dict[str, Any] = {"sub": str(user.public_id)}
        if "profile" in scopes:
            who["name"] = user.name
            if user.language:
                who["locale"] = user.language
        if "email" in scopes:
            who["email"] = user.email
            who["email_verified"] = user.is_email_confirmed
        return who
