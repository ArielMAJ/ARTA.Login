"""
Who can have an account in an app, and who can log in to it. The two are apart, so that new
accounts can stop while the people who already have one go on.
"""

import re
from enum import StrEnum
from typing import TYPE_CHECKING

from fastapi_async_sqlalchemy import db
from sqlalchemy import func, select

from src.configs.projects import LoginMethod, Project, WhoEnters, WhoRegisters
from src.database.models.apps import App
from src.database.models.openid import Consent
from src.database.models.users import User
from src.exceptions.http_exceptions import NotLetInException
from src.services.limit_service import Limit, LimitService

if TYPE_CHECKING:
    from collections.abc import Iterable

MOST_EMAILS = 500
MOST_PEOPLE = 1_000_000
EMAIL = re.compile(r"[^\s@<>\"\x00-\x1f]{1,64}@[a-z0-9-]+(\.[a-z0-9-]+)+")


class Why(StrEnum):
    """What the app hears. It explains it to the person"""

    CLOSED = "registration_closed"
    NOT_INVITED = "not_invited"
    FULL = "accounts_full"
    NOT_ALLOWED = "not_allowed"
    TOO_MANY = "too_many_people"


def clean_emails(emails: "Iterable[str]") -> list[str]:
    """Raises ValueError with the first one that isn't an email."""
    cleaned = {email.strip().lower() for email in emails} - {""}
    for email in cleaned:
        if len(email) > 255 or not EMAIL.fullmatch(email):
            raise ValueError(email)
    return sorted(cleaned)


class AccessService:
    @staticmethod
    def can_enter(project: Project, email: str) -> bool:
        return (
            project.who_enters is WhoEnters.EVERYONE
            or email.lower() in project.allowed_emails
        )

    @staticmethod
    def require_enter(project: Project, email: str) -> None:
        """Only after the person showed who they are, or it would say who is in the list."""
        if not AccessService.can_enter(project, email):
            raise NotLetInException(Why.NOT_ALLOWED)

    @staticmethod
    async def require_register(project: Project, email: str) -> bool:
        """If this one takes the last place, for who creates it to tell the owner."""
        if project.who_registers is WhoRegisters.NOBODY:
            raise NotLetInException(Why.CLOSED)
        is_invited = email.lower() in project.allowed_emails
        if project.who_registers is WhoRegisters.LIST and not is_invited:
            raise NotLetInException(Why.NOT_INVITED)
        # An account that couldn't be used would only take the place of another
        AccessService.require_enter(project, email)
        if project.max_accounts is None:
            return False
        # One at a time until the end of the request, so that many at the same time
        # don't all see the last place free
        await db.session.execute(
            select(App.id).where(App.id == project.app_id).with_for_update()
        )
        free = await AccessService.free_places(project)
        if free <= 0:
            await LimitService.reached(project, Limit.ACCOUNTS)
            raise NotLetInException(Why.FULL)
        return free == 1

    @staticmethod
    async def free_places(project: Project) -> int:
        """Of an app with a limit. Under zero when the limit came after the accounts."""
        accounts = (await AccessService.accounts_of([project])).get(project.app_id, 0)
        return project.max_accounts - accounts

    @staticmethod
    async def is_full(project: Project) -> bool:
        if project.max_accounts is None:
            return False
        return await AccessService.free_places(project) <= 0

    @staticmethod
    async def accounts_of(projects: list[Project]) -> dict[int, int]:
        """How many each one has. Some apps have no accounts here, only who they know."""
        own = await _count(User.app_id)
        known = await _count(Consent.app_id)
        return {
            project.app_id: own.get(project.app_id, 0)
            if LoginMethod.PASSWORD in project.login_methods
            else max(own.get(project.app_id, 0), known.get(project.app_id, 0))
            for project in projects
            if project.app_id is not None
        }


async def _count(app_id) -> dict[int, int]:
    rows = await db.session.execute(
        select(app_id, func.count()).where(app_id.is_not(None)).group_by(app_id)
    )
    return {found: count for found, count in rows}
