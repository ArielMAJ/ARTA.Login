"""
Tells who takes care of the platform when an app reaches one of its limits. Only who has
just counted calls it, so it costs nothing while there is room.
"""

from enum import StrEnum
from uuid import uuid4

from fastapi_async_sqlalchemy import db

from src.configs.projects import Project
from src.database.models.switches import LIMIT_EMAILS
from src.services.owner_service import OwnerService
from src.utils import redis_client
from src.utils.afterwards import afterwards

QUIET_SECONDS = 24 * 60 * 60
"""An app can stay at its limit, with people coming and going"""


class Limit(StrEnum):
    ACCOUNTS = "accounts"
    ONLINE = "online"


class LimitService:
    @staticmethod
    async def reached(project: Project, limit: Limit) -> None:
        most = project.max_accounts if limit is Limit.ACCOUNTS else project.max_online
        # With zero accounts it was closed on purpose
        if most and OwnerService.has_emails():
            await afterwards(LimitService._tell(project, limit, most))

    @staticmethod
    async def _tell(project: Project, limit: Limit, most: int) -> None:
        """Another limit is told at once, also in the same day."""
        told = f"limit:told:{project.id}:{limit}:{most}"
        is_first = await redis_client.ask(
            lambda redis: redis.set(told, 1, nx=True, ex=QUIET_SECONDS)
        )
        if not is_first:
            return
        # The request may be over, and its connection too
        async with db():
            is_on = await OwnerService.is_on(LIMIT_EMAILS)
        words, app = OwnerService.words(), project.name or project.id
        said = words["limits"][limit]
        went = is_on and await OwnerService.send(
            said["subject"].format(app=app),
            f"{said['text']} {words['limits']['once']}",
            app,
            {"limit": str(most)},
            f"limit:{uuid4()}",
        )
        if not went:
            await redis_client.ask(lambda redis: redis.delete(told))
