"""
Tells ARTA.Notifications about each new account, for who takes care of the platform to get
an email. Nobody waits for that email, and nothing here stops a person from entering.
"""

import httpx
from fastapi_async_sqlalchemy import db
from loguru import logger
from sqlalchemy import select

from src.configs.envs import Config
from src.configs.projects import LoginMethod, Project
from src.database.models.apps import App
from src.database.models.identities import Identity
from src.database.models.users import User
from src.utils.visitors import Visitor

TIMEOUT_SECONDS = 5
ARTA = "ARTA account"


async def _send(url: str, body: dict, headers: dict[str, str]) -> httpx.Response:
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        return await client.post(url, json=body, headers=headers)


class SignupService:
    @staticmethod
    async def tell(project: Project, user: User, visitor: Visitor) -> None:
        """
        Of a new account, and of one that was connected to another. If the email with it
        already went out, the second one changes nothing.
        """
        settings = Config.NOTIFICATIONS
        if not (settings.URL and settings.API_KEY):
            return
        body = await SignupService._describe(project, user, visitor)
        headers = {"API-KEY": settings.API_KEY}
        if settings.BYPASS_SECRET:
            headers["x-vercel-protection-bypass"] = settings.BYPASS_SECRET
        try:
            response = await _send(f"{settings.URL}/signups", body, headers)
        except httpx.HTTPError as error:
            logger.error(f"New account wasn't told: {type(error).__name__}")
            return
        if not response.is_success:
            logger.error(f"New account wasn't told: {response.status_code}")

    @staticmethod
    async def _describe(project: Project, user: User, visitor: Visitor) -> dict:
        linked = [
            identity.provider for identity in await Identity.get_all(user_id=user.id)
        ]
        app = await App.get_by_id(project.app_id) if project.app_id else None
        # The accounts of no app are the ARTA ones
        others = await db.session.execute(
            select(App.name)
            .select_from(User)
            .join(App, App.id == User.app_id, isouter=True)
            .where(User.email == user.email, User.id != user.id)
        )
        return {
            "app": app.slug if app else "arta",
            "app_name": app.name if app else ARTA,
            "account": str(user.public_id),
            "name": user.name,
            "email": user.email,
            "method": linked[0]
            if linked and not user.has_password
            else LoginMethod.PASSWORD.value,
            "linked": linked,
            "other_apps": sorted({name or ARTA for name in others.scalars()})[:20],
            "is_email_confirmed": user.is_email_confirmed,
            "language": user.language,
            "ip": visitor.ip,
            "location": visitor.location,
            "device": visitor.device,
        }
