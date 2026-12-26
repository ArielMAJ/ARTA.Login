"""Confirming an email and choosing a new password, with links sent by email."""

import asyncio
import hashlib
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi_async_sqlalchemy import db
from loguru import logger
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from src.configs.projects import Project
from src.database.models.email_tokens import EmailToken
from src.database.models.identities import Identity
from src.database.models.users import User
from src.exceptions.http_exceptions import (
    EmailNotSentException,
    EmailsNotAvailableException,
    InvalidLinkException,
)
from src.services.notification_service import NotificationService
from src.utils.auth_util import get_password_hash
from src.utils.rate_limits import CONFIRMATION, RESET, begin_wait, end_wait

Purpose = Literal["confirm", "reset"]

CONFIRM_MINUTES = 24 * 60
RESET_MINUTES = 60
ANSWER_AFTER_SECONDS = 3
"""
Sending an email takes time. So asking to reset a password always takes at least this,
or a quick answer would say that the account doesn't exist.
"""


class EmailLinkService:
    @classmethod
    async def send_confirmation(
        cls,
        project: Project,
        user: User,
        language: str | None = None,
        flow_id: str = "",
    ) -> None:
        """With a flow, the page of the link goes back to the app that asked it."""
        cls._require_emails(project)
        if user.is_email_confirmed:
            return
        try:
            await cls._send_link(project, user, "confirm", language, flow_id)
        except EmailNotSentException:
            await end_wait(CONFIRMATION, str(user.id))
            raise

    @classmethod
    async def welcome(cls, project: Project, user: User, flow_id: str = "") -> None:
        """
        The first email of a new account, which exists even if it fails. Then whoever
        shows the account says it, and the person can ask for another one.
        """
        await begin_wait(CONFIRMATION, str(user.id))
        try:
            await cls.send_confirmation(project, user, flow_id=flow_id)
            user.is_email_sent = True
        except EmailNotSentException:
            user.is_email_sent = False

    @classmethod
    async def confirm(cls, project: Project, token: str) -> None:
        user_id = await cls._use(project, token, "confirm")
        await db.session.execute(
            update(User).where(User.id == user_id).values(is_email_confirmed=True)
        )

    @classmethod
    async def request_reset(
        cls,
        project: Project,
        email: str,
        language: str | None = None,
        flow_id: str = "",
    ) -> None:
        """
        Ends the same way whether or not there is an account. So a service that is down
        is found before looking for one, and then everyone gets the same error.
        """
        cls._require_emails(project)
        started = time.monotonic()
        try:
            await NotificationService.require_working()
        except EmailNotSentException:
            await end_wait(RESET, f"{project.id} {email}")
            raise
        user = await User.get_by_email(email, project.app_id)
        if user and user.can_enter:
            try:
                await cls._send_link(project, user, "reset", language, flow_id)
            except EmailNotSentException:
                pass  # Already in the log. Saying it would show that the account exists
        await asyncio.sleep(max(0, ANSWER_AFTER_SECONDS - (time.monotonic() - started)))

    @classmethod
    async def reset(
        cls,
        project: Project,
        token: str,
        password: str,
        language: str | None = None,
    ) -> None:
        """Changes the password and logs out everywhere."""
        user_id = await cls._use(project, token, "reset")
        user = await User.get_by_id(user_id)
        if not user.can_enter:
            raise InvalidLinkException()
        email, name = user.email, user.name
        language = language or user.language
        if user.has_password and not user.is_email_confirmed:
            # Whoever made the account before its owner could have left another way in
            await db.session.execute(
                delete(Identity).where(Identity.user_id == user_id)
            )
        await db.session.execute(
            update(User)
            .where(User.id == user_id)
            .values(
                password=get_password_hash(password),
                session_version=User.session_version + 1,
                # The link only arrived at this address
                is_email_confirmed=True,
            )
        )
        await cls.forget_links(user_id)
        await db.session.commit()
        await cls.tell_password_changed(project, email, name, language)

    @staticmethod
    async def tell_password_changed(
        project: Project, email: str, name: str, language: str | None
    ) -> None:
        """So that the owner of the account finds out when it was someone else."""
        if not NotificationService.settings_of(project):
            return
        try:
            await NotificationService.send(
                project,
                "password-changed",
                email,
                name,
                "forgot-password",
                None,
                language,
            )
        except EmailNotSentException:
            pass  # The password was changed anyway

    @staticmethod
    async def forget_reset(user_id: int) -> None:
        await db.session.execute(
            delete(EmailToken).where(
                EmailToken.user_id == user_id, EmailToken.purpose == "reset"
            )
        )

    @staticmethod
    async def forget_links(user_id: int) -> None:
        await db.session.execute(
            delete(EmailToken).where(EmailToken.user_id == user_id)
        )

    @classmethod
    async def _send_link(
        cls,
        project: Project,
        user: User,
        purpose: Purpose,
        language: str | None,
        flow_id: str,
    ) -> None:
        """In the language that is on now, or in the last one that the person used."""
        template, page, minutes = {
            "confirm": ("confirm-email", "confirm-email", CONFIRM_MINUTES),
            "reset": ("reset-password", "reset-password", RESET_MINUTES),
        }[purpose]
        email, name, user_id = user.email, user.name, user.id
        language = language or user.language
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        values = {
            "token_hash": cls._hash(token),
            "expires_at": now + timedelta(minutes=minutes),
            "created_at": now,
            "updated_at": now,
        }
        await db.session.execute(
            insert(EmailToken)
            .values(user_id=user_id, purpose=purpose, **values)
            .on_conflict_do_update(
                constraint="uq_email_tokens_user_purpose", set_=values
            )
        )
        # Before sending, so the link already works when it arrives
        await db.session.commit()
        # After the "#", which browsers never send to a server, so it isn't in any log
        await NotificationService.send(
            project,
            template,
            email,
            name,
            f"{page}#token={token}" + (f"&flow={flow_id}" if flow_id else ""),
            minutes,
            language,
        )
        logger.info(f"Email {template} sent to user {user_id}")

    @classmethod
    async def _use(cls, project: Project, token: str, purpose: Purpose) -> int:
        """
        Returns whose it is. It is deleted, so it can't be used again. The one of another
        app stays as it was.
        """
        result = await db.session.execute(
            delete(EmailToken)
            .where(
                EmailToken.token_hash == cls._hash(token),
                EmailToken.purpose == purpose,
                EmailToken.expires_at > datetime.now(timezone.utc),
                EmailToken.user_id.in_(
                    select(User.id).where(User.app_id == project.app_id)
                ),
            )
            .returning(EmailToken.user_id)
        )
        user_id = result.scalar_one_or_none()
        if user_id is None:
            raise InvalidLinkException()
        return user_id

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    @staticmethod
    def _require_emails(project: Project) -> None:
        if not NotificationService.settings_of(project):
            raise EmailsNotAvailableException()
