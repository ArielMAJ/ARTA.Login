"""
Logging in to the account of an app with an account of somewhere else: ARTA, Google,
Apple or GitHub. An email alone never opens an account that already exists: who has it writes its
password first, and only then both are connected.
"""

import json
import secrets
from dataclasses import asdict, dataclass, replace
from typing import Any
from urllib.parse import urlencode

from fastapi_async_sqlalchemy import db
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from src.configs.envs import Config
from src.configs.projects import LoginMethod, Project
from src.database.models.apps import App
from src.database.models.identities import Identity
from src.database.models.user_types import UserType
from src.database.models.users import User
from src.exceptions.http_exceptions import (
    AlreadyConnectedException,
    CredentialsException,
    EmailNotSentException,
    InvalidLinkException,
    MethodNotAllowedException,
    NoEmailException,
    OnlyLoginException,
    UserAlreadyRegistereException,
)
from src.services.access_service import AccessService
from src.services.email_link_service import EmailLinkService
from src.services.limit_service import Limit, LimitService
from src.services.notification_service import NotificationService
from src.services.openid_service import (
    CODE_SECONDS,
    OpenIdService,
    Refused,
    ask,
    is_proof,
    place,
)
from src.services.provider_service import Someone
from src.utils.auth_util import NO_PASSWORD, verify_password_of
from src.utils.enums import UserTypeEnum
from src.utils.rate_limits import LOGIN

TICKET_SECONDS = 10 * 60


class ExternalFlow(BaseModel):
    """What an app asked, while the person is in the page of Google, Apple or GitHub."""

    provider: str
    app_id: int
    redirect_uri: str
    challenge: str = Field(max_length=200)
    state: str = Field(max_length=1000)
    nonce: str = Field(default_factory=lambda: secrets.token_urlsafe(32))
    verifier: str = Field(default_factory=lambda: secrets.token_urlsafe(48))

    def answer(self, **values: str) -> str:
        """Where the person goes back to."""
        query = urlencode({**values, "state": self.state, "iss": Config.SITE_URL})
        return f"{self.redirect_uri}{'&' if '?' in self.redirect_uri else '?'}{query}"


async def begin(flow: ExternalFlow, seconds: int) -> str:
    flow_id = secrets.token_urlsafe(32)
    text = flow.model_dump_json()
    await ask(lambda redis: redis.set(place("external", flow_id), text, seconds))
    return flow_id


async def take(flow_id: str) -> ExternalFlow | None:
    """It works once."""
    if len(flow_id) > 64:
        return None
    text = await ask(lambda redis: redis.getdel(place("external", flow_id)))
    return ExternalFlow.model_validate_json(text) if text else None


async def write_code(flow: ExternalFlow, someone: Someone, language: str) -> str:
    """For the app to ask who it is. Only its server can, and only with its verifier."""
    code = secrets.token_urlsafe(32)
    text = json.dumps(
        {
            "app": flow.app_id,
            "redirect_uri": flow.redirect_uri,
            "challenge": flow.challenge,
            "someone": asdict(replace(someone, language=language)),
        }
    )
    # Not the same place of the codes of ARTA, which open much more
    await ask(lambda redis: redis.set(place("someone", code), text, CODE_SECONDS))
    return code


@dataclass(frozen=True)
class Opened:
    """The account to log in to, or what is missing and a ticket to go on."""

    user: User | None = None
    missing: str = ""
    """`password` of the account that has the same email, or `account`, to create it"""
    ticket: str = ""
    email: str = ""


class ExternalService:
    def __init__(self, project: Project):
        if project.app_id is None:
            raise MethodNotAllowedException()  # Those already are ARTA accounts
        self.project = project

    async def open(
        self, code: str, verifier: str, redirect_uri: str, current: User | None = None
    ) -> Opened:
        """With `current`, connects to the account that is logged in."""
        app = await App.get_by_id(self.project.app_id)
        person = await self._redeem(app, code, verifier, redirect_uri)
        # Also here, as an admin could turn it off meanwhile
        if person.provider not in self.project.login_methods:
            raise MethodNotAllowedException()
        found = await Identity.get(
            app_id=app.id, provider=person.provider, subject=person.subject
        )
        if current:
            return await self._connect_to(current, found, person)
        if found:
            user = await User.get_by_id(found.user_id)
            if not user.can_enter:
                raise CredentialsException()
            return Opened(user)
        if not person.email:
            raise NoEmailException()
        user = await User.get_by_email(person.email, app.id)
        if not user:
            # Before the ticket, to say it at once
            await AccessService.require_register(self.project, person.email)
        return await self._wait(person, user)

    async def _redeem(
        self, app: App, code: str, verifier: str, redirect_uri: str
    ) -> Someone:
        """Who it is, with the code of the others or with the one of ARTA."""
        text = await ask(lambda redis: redis.getdel(place("someone", code)))
        if text:
            asked = json.loads(text)
            if not is_proof(asked, app, redirect_uri, verifier):
                raise InvalidLinkException()
            return Someone(**asked["someone"])
        if LoginMethod.ARTA not in self.project.login_methods:
            # A wrong code, or one of ARTA that was turned off
            if not self._has_others():
                raise MethodNotAllowedException()
            raise InvalidLinkException()
        try:
            # The key of the app already said who is asking
            user, _ = await OpenIdService.redeem(
                app, True, code, redirect_uri, verifier
            )
        except Refused:
            raise InvalidLinkException() from None
        if not user.is_email_confirmed:
            raise InvalidLinkException()
        return Someone(
            provider=LoginMethod.ARTA.value,
            subject=str(user.public_id),
            email=user.email,
            is_email_confirmed=True,
            name=user.name,
            language=user.language,
        )

    def _has_others(self) -> bool:
        others = {LoginMethod.GOOGLE, LoginMethod.APPLE, LoginMethod.GITHUB}
        return bool(others & set(self.project.login_methods))

    async def _connect_to(
        self, current: User, found: Identity | None, person: Someone
    ) -> Opened:
        if found and found.user_id == current.id:
            return Opened(current)
        if found:
            raise AlreadyConnectedException()
        if current.has_password:
            return await self._wait(person, current)
        await self._remember(current, person.provider, person.subject)
        return Opened(current)

    async def _wait(self, person: Someone, user: User | None) -> Opened:
        ticket = secrets.token_urlsafe(32)
        kept = {
            "app": self.project.app_id,
            **asdict(person),
            "user": user.id if user else None,
        }
        text = json.dumps(kept)
        await ask(
            lambda redis: redis.set(place("ticket", ticket), text, TICKET_SECONDS)
        )
        email = user.email if user else person.email
        return Opened(None, "password" if user else "account", ticket, email)

    async def _read(self, ticket: str, *, take: bool) -> dict[str, Any]:
        key = place("ticket", ticket)
        text = await ask(lambda redis: redis.get(key))
        kept = json.loads(text) if text else None
        if not kept or kept["app"] != self.project.app_id:
            raise InvalidLinkException()
        # Of many at the same time, only one deletes it
        if take and not await ask(lambda redis: redis.delete(key)):
            raise InvalidLinkException()
        return kept

    async def create(self, ticket: str, send_email: bool = True) -> User:
        """A new account, without a password. Asking to reset it chooses one."""
        kept = await self._read(ticket, take=True)
        if kept["user"] is not None:
            raise InvalidLinkException()
        is_last = await AccessService.require_register(self.project, kept["email"])
        kind = await UserType.get_by_title(UserTypeEnum.USER)
        try:
            user = await User.new(
                app_id=self.project.app_id,
                user_type_id=kind.id,
                name=kept["name"],
                email=kept["email"],
                password=NO_PASSWORD,
                is_email_confirmed=kept["is_email_confirmed"],
                language=kept["language"],
            )
        except IntegrityError:
            await db.session.rollback()
            raise UserAlreadyRegistereException(kept["email"]) from None
        if is_last:
            await LimitService.reached(self.project, Limit.ACCOUNTS)
        await self._remember(user, kept["provider"], kept["subject"])
        logger.info(f"Account created with {kept['provider']}: {user.id=}")
        emails = NotificationService.settings_of(self.project)
        if emails and send_email and not user.is_email_confirmed:
            try:
                await EmailLinkService.send_confirmation(self.project, user)
            except EmailNotSentException:
                pass  # The account exists, and can ask for another email
        return user

    async def connect(self, ticket: str, password: str) -> User:
        kept = await self._read(ticket, take=False)
        user = await User.get_by_id(kept["user"]) if kept["user"] else None
        if not user:
            raise InvalidLinkException()
        # The same count as in the login, or this would be another place to guess it
        await LOGIN.consume(f"{self.project.id} {user.email}")
        if not await verify_password_of(password, user.password) or not user.can_enter:
            raise CredentialsException()
        await self._read(ticket, take=True)
        await self._remember(user, kept["provider"], kept["subject"])
        logger.info(f"Connected with {kept['provider']}: {user.id=}")
        return user

    async def _remember(self, user: User, provider: str, subject: str) -> None:
        try:
            await Identity.new(
                user_id=user.id,
                app_id=self.project.app_id,
                provider=provider,
                subject=subject,
            )
        except IntegrityError:
            await db.session.rollback()
            raise AlreadyConnectedException() from None

    @staticmethod
    async def providers_of(user: User) -> list[str]:
        found = await Identity.get_all(user_id=user.id)
        return sorted(identity.provider for identity in found)

    async def disconnect(self, user: User, provider: str) -> None:
        """Never the only way that the person has to come back."""
        if (
            not user.has_password
            or LoginMethod.PASSWORD not in self.project.login_methods
        ):
            raise OnlyLoginException()
        await db.session.execute(
            delete(Identity).where(
                Identity.user_id == user.id, Identity.provider == provider
            )
        )
