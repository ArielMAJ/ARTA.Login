"""
Logging in to the account of an app with an account of somewhere else, for now the ARTA
account. An email alone never opens an account that already exists: who has it writes its
password first, and only then both are connected.
"""

import json
import secrets
from dataclasses import dataclass
from typing import Any

from fastapi_async_sqlalchemy import db
from loguru import logger
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from src.configs.projects import LoginMethod, Project
from src.database.models.apps import App
from src.database.models.identities import Identity
from src.database.models.user_types import UserType
from src.database.models.users import User
from src.exceptions.http_exceptions import (
    AlreadyConnectedException,
    CredentialsException,
    InvalidLinkException,
    MethodNotAllowedException,
    OnlyLoginException,
    UserAlreadyRegistereException,
)
from src.services.access_service import AccessService
from src.services.openid_service import OpenIdService, Refused, ask, place
from src.utils.auth_util import NO_PASSWORD, verify_password_of
from src.utils.enums import UserTypeEnum
from src.utils.rate_limits import LOGIN

TICKET_SECONDS = 10 * 60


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
        if LoginMethod.ARTA not in self.project.login_methods:
            raise MethodNotAllowedException()
        app = await App.get_by_id(self.project.app_id)
        try:
            # The key of the app already said who is asking
            person, _ = await OpenIdService.redeem(
                app, True, code, redirect_uri, verifier
            )
        except Refused:
            raise InvalidLinkException() from None
        if not person.is_email_confirmed:
            raise InvalidLinkException()
        subject = str(person.public_id)
        found = await Identity.get(
            app_id=app.id, provider=LoginMethod.ARTA.value, subject=subject
        )
        if current:
            return await self._connect_to(current, found, person)
        if found:
            user = await User.get_by_id(found.user_id)
            if not user.can_enter:
                raise CredentialsException()
            return Opened(user)
        user = await User.get_by_email(person.email, app.id)
        if not user:
            # Before the ticket, to say it at once
            await AccessService.require_register(self.project, person.email)
        return await self._wait(person, user)

    async def _connect_to(
        self, current: User, found: Identity | None, person: User
    ) -> Opened:
        if found and found.user_id == current.id:
            return Opened(current)
        if found:
            raise AlreadyConnectedException()
        if current.has_password:
            return await self._wait(person, current)
        await self._remember(current, str(person.public_id))
        return Opened(current)

    async def _wait(self, person: User, user: User | None) -> Opened:
        ticket = secrets.token_urlsafe(32)
        kept = {
            "app": self.project.app_id,
            "subject": str(person.public_id),
            "email": person.email,
            "name": person.name,
            "language": person.language,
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

    async def create(self, ticket: str) -> User:
        """A new account, without a password. Asking to reset it chooses one."""
        kept = await self._read(ticket, take=True)
        if kept["user"] is not None:
            raise InvalidLinkException()
        await AccessService.require_register(self.project, kept["email"])
        kind = await UserType.get_by_title(UserTypeEnum.USER)
        try:
            user = await User.new(
                app_id=self.project.app_id,
                user_type_id=kind.id,
                name=kept["name"],
                email=kept["email"],
                password=NO_PASSWORD,
                is_email_confirmed=True,
                language=kept["language"],
            )
        except IntegrityError:
            await db.session.rollback()
            raise UserAlreadyRegistereException(kept["email"]) from None
        await self._remember(user, kept["subject"])
        logger.info(f"Account created with ARTA: {user.id=}")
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
        await self._remember(user, kept["subject"])
        logger.info(f"Connected with ARTA: {user.id=}")
        return user

    async def _remember(self, user: User, subject: str) -> None:
        try:
            await Identity.new(
                user_id=user.id,
                app_id=self.project.app_id,
                provider=LoginMethod.ARTA.value,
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
