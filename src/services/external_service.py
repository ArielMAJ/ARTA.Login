"""
Logging in to the account of an app with an account of somewhere else: ARTA, Google,
Apple or GitHub. An email alone never opens an account that already exists: the person
first shows that it is theirs, and only then both are connected. With its password, with
another login that already opens it, or with a code sent to its email.
"""

import json
import secrets
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from typing import Any
from urllib.parse import urlencode

from fastapi_async_sqlalchemy import db
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from src.configs.envs import Config
from src.configs.projects import LoginMethod, Project
from src.database.models.apps import App
from src.database.models.identities import Identity
from src.database.models.user_types import UserType
from src.database.models.users import User
from src.exceptions.http_exceptions import (
    AlreadyConnectedException,
    AnotherPersonException,
    CodeOverException,
    CredentialsException,
    EmailNotSentException,
    EmailsNotAvailableException,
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
from src.utils.rate_limits import LINK_CODE, LOGIN, ask_email, end_wait

TICKET_SECONDS = 10 * 60
CODE_TRIES = 5
EMAIL = "email"
"""The way of who has no other: a code sent to the email of the account"""
NAMES = {"arta": "ARTA", "google": "Google", "apple": "Apple", "github": "GitHub"}

# Counts the try and compares in one operation, so many at the same time don't get more
TRY_CODE = """
local code = redis.call('HGET', KEYS[1], 'code')
if not code then return -1 end
if redis.call('HINCRBY', KEYS[1], 'tries', 1) > tonumber(ARGV[2]) then
  redis.call('DEL', KEYS[1])
  return -1
end
if code ~= ARGV[1] then return 0 end
redis.call('DEL', KEYS[1])
return 1
"""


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
    ways: tuple[str, ...] = ()
    """To show that the account that has the same email is of the person"""


def _hash(ticket: str, code: str) -> str:
    """With the ticket, or a list of every code would tell it."""
    return sha256(f"{ticket} {code}".encode()).hexdigest()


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
            return await self._wait(person, current, is_inside=True)
        await self._join(current, person.provider, person.subject)
        return Opened(current)

    async def _wait(
        self, person: Someone, user: User | None, is_inside: bool = False
    ) -> Opened:
        ticket = secrets.token_urlsafe(32)
        kept = {
            "app": self.project.app_id,
            **asdict(person),
            "user": user.id if user else None,
            "is_inside": is_inside,
        }
        text = json.dumps(kept)
        await ask(
            lambda redis: redis.set(place("ticket", ticket), text, TICKET_SECONDS)
        )
        if not user:
            return Opened(None, "account", ticket, person.email)
        is_known = is_inside or person.is_email_confirmed
        ways = await self._ways_of(user, person.provider, is_known)
        return Opened(None, "password", ticket, user.email, ways)

    async def _ways_of(
        self, user: User, provider: str, is_known: bool
    ) -> tuple[str, ...]:
        """
        How the account opens is only said to who surely has its email, or is already in
        it. The others can try the ways that say nothing about it.
        """
        on = self.project.login_methods
        ways = []
        if is_known:
            mine = await self.providers_of(user)
            ways += [one for one in mine if one != provider and one in on]
        if LoginMethod.PASSWORD in on and (user.has_password or not is_known):
            ways.append(LoginMethod.PASSWORD.value)
        if NotificationService.settings_of(self.project):
            ways.append(EMAIL)
        return tuple(ways)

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
            await EmailLinkService.welcome(self.project, user)
        return user

    async def _waiting(self, ticket: str) -> tuple[dict[str, Any], User]:
        """The account that the ticket is for. It stays, for a wrong try to go on."""
        kept = await self._read(ticket, take=False)
        user = await User.get_by_id(kept["user"]) if kept["user"] else None
        if not user or not user.can_enter:
            raise InvalidLinkException()
        return kept, user

    async def _finish(self, ticket: str, user: User, how: str) -> User:
        kept = await self._read(ticket, take=True)
        if how == EMAIL and not user.is_email_confirmed:
            # Who is already inside keeps what opens the account
            if not kept["is_inside"]:
                await self._give_to_owner(user)
            await user.update(is_email_confirmed=True)
        await self._join(user, kept["provider"], kept["subject"])
        logger.info(f"Connected with {kept['provider']}, by {how}: {user.id=}")
        return user

    async def connect(self, ticket: str, password: str) -> User:
        _, user = await self._waiting(ticket)
        if LoginMethod.PASSWORD not in self.project.login_methods:
            raise MethodNotAllowedException()
        # The same count as in the login, or this would be another place to guess it
        await LOGIN.consume(f"{self.project.id} {user.email}")
        if not await verify_password_of(password, user.password):
            raise CredentialsException()
        return await self._finish(ticket, user, "password")

    async def connect_with_login(
        self, ticket: str, code: str, verifier: str, redirect_uri: str
    ) -> User:
        """Who logs in with what already opens the account can connect another one."""
        _, user = await self._waiting(ticket)
        app = await App.get_by_id(self.project.app_id)
        person = await self._redeem(app, code, verifier, redirect_uri)
        if person.provider not in self.project.login_methods:
            raise MethodNotAllowedException()
        found = await Identity.get(
            app_id=app.id, provider=person.provider, subject=person.subject
        )
        if not found or found.user_id != user.id:
            raise AnotherPersonException()
        return await self._finish(ticket, user, person.provider)

    async def send_code(self, ticket: str) -> None:
        """It only works with this ticket, so in the browser that asked for it."""
        _, user = await self._waiting(ticket)
        if not NotificationService.settings_of(self.project):
            raise EmailsNotAvailableException()
        who = f"{self.project.id} {user.email}"
        await ask_email(LINK_CODE, who)
        code = f"{secrets.randbelow(10**6):06}"
        key, text = place("link-code", ticket), _hash(ticket, code)

        def keep(redis: Any) -> None:
            with redis.pipeline(transaction=True) as pipe:
                pipe.delete(key)
                pipe.hset(key, "code", text)
                pipe.expire(key, TICKET_SECONDS)
                # Both last the same, or the code would arrive for nothing
                pipe.expire(place("ticket", ticket), TICKET_SECONDS)
                pipe.execute()

        await ask(keep)
        try:
            await NotificationService.send(
                self.project,
                "login-code",
                user.email,
                user.name,
                None,
                TICKET_SECONDS // 60,
                user.language,
                code=code,
            )
        except EmailNotSentException:
            await end_wait(LINK_CODE, who)
            raise

    async def connect_with_code(self, ticket: str, code: str) -> User:
        _, user = await self._waiting(ticket)
        written = "".join(code.split())
        right = await ask(
            lambda redis: redis.eval(
                TRY_CODE,
                1,
                place("link-code", ticket),
                _hash(ticket, written),
                CODE_TRIES,
            )
        )
        if right < 0:
            raise CodeOverException()
        if not right:
            raise CredentialsException()
        return await self._finish(ticket, user, EMAIL)

    @staticmethod
    async def _give_to_owner(user: User) -> None:
        """
        Nobody had shown that the email was theirs, so someone else could have made the
        account to wait for its owner. What opened it before doesn't open it anymore.
        """
        await db.session.execute(delete(Identity).where(Identity.user_id == user.id))
        await EmailLinkService.forget_links(user.id)
        await user.update(
            password=NO_PASSWORD,
            session_version=user.session_version + 1,
        )

    async def _join(self, user: User, provider: str, subject: str) -> None:
        """Connects them, and tells the owner, who finds out if it was someone else."""
        await self._remember(user, provider, subject)
        email, name, language = user.email, user.name, user.language
        await db.session.commit()
        try:
            await NotificationService.send(
                self.project,
                "login-connected",
                email,
                name,
                "",
                None,
                language,
                item={"name": NAMES.get(provider, provider)},
            )
        except (EmailNotSentException, EmailsNotAvailableException):
            pass  # They are connected anyway, and the reason is already in the log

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
        # One at a time, or two at once would take the last two
        await db.session.execute(
            select(User.id).where(User.id == user.id).with_for_update()
        )
        on = self.project.login_methods
        has_password = user.has_password and LoginMethod.PASSWORD in on
        others = [
            one
            for one in await self.providers_of(user)
            if one != provider and one in on
        ]
        if not has_password and not others:
            raise OnlyLoginException()
        await db.session.execute(
            delete(Identity).where(
                Identity.user_id == user.id, Identity.provider == provider
            )
        )
