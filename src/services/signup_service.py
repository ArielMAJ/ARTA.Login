"""
Sends an email about each new account, at once, to who takes care of the platform. Nothing
here stops a person from entering.
"""

from datetime import datetime

import httpx
from fastapi_async_sqlalchemy import db
from loguru import logger
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from src.configs.envs import Config
from src.configs.projects import LoginMethod, Project
from src.database.models.apps import App
from src.database.models.identities import Identity
from src.database.models.switches import SIGNUP_EMAILS, Switch
from src.database.models.users import User
from src.languages import DEFAULT, LANGUAGES
from src.utils.visitors import Visitor

TIMEOUT_SECONDS = 10
"""The person is waiting. ARTA.Notifications usually takes one or two"""
ARTA = "ARTA account"
MOST_APPS = 20


async def _send(url: str, body: dict, headers: dict[str, str]) -> httpx.Response:
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        return await client.post(url, json=body, headers=headers)


class SignupService:
    @staticmethod
    async def is_on() -> bool:
        """On until someone turns it off."""
        switch = await Switch.get(name=SIGNUP_EMAILS)
        return switch is None or switch.is_on

    @staticmethod
    async def turn(is_on: bool, by: str) -> None:
        now = datetime.now().astimezone()
        changed = {"is_on": is_on, "changed_by": by, "updated_at": now}
        await db.session.execute(
            insert(Switch)
            .values(name=SIGNUP_EMAILS, created_at=now, **changed)
            .on_conflict_do_update(index_elements=[Switch.name], set_=changed)
        )

    @classmethod
    async def tell(cls, project: Project, user: User, visitor: Visitor) -> None:
        settings = Config.NOTIFICATIONS
        if not (settings.URL and settings.API_KEY and await cls.is_on()):
            return
        body = await cls._write(project, user, visitor)
        # The account is saved before, whatever happens to the email. And the database
        # doesn't wait for it
        await db.session.commit()
        headers = {"API-KEY": settings.API_KEY}
        if settings.BYPASS_SECRET:
            headers["x-vercel-protection-bypass"] = settings.BYPASS_SECRET
        try:
            response = await _send(f"{settings.URL}/reports", body, headers)
        except httpx.HTTPError as error:
            logger.error(f"New account wasn't told: {type(error).__name__}")
            return
        if not response.is_success:
            logger.error(f"New account wasn't told: {response.status_code}")

    @staticmethod
    async def _write(project: Project, user: User, visitor: Visitor) -> dict:
        """Without an address, it goes to the one in ARTA.Notifications."""
        language = Config.OWNER_LANGUAGE
        language = language if language in LANGUAGES else DEFAULT
        words = LANGUAGES[language]
        methods, none = words["methods"], words["none"]
        linked = [
            identity.provider for identity in await Identity.get_all(user_id=user.id)
        ]
        method = linked[0] if linked and not user.has_password else LoginMethod.PASSWORD
        app = await App.get_by_id(project.app_id) if project.app_id else None
        # The accounts of no app are the ARTA ones
        found = await db.session.scalars(
            select(App.name)
            .select_from(User)
            .join(App, App.id == User.app_id, isouter=True)
            .where(User.email == user.email, User.id != user.id)
        )
        others = sorted({name or ARTA for name in found})[:MOST_APPS]
        # A project of the settings shares the ARTA accounts, but isn't the site of them
        app_name = app.name if app else ARTA if project.id == "arta" else project.id
        name = user.name or words["unknown"]
        said = {
            "email": user.email,
            "app": app_name,
            "method": methods[method],
            "linked": ", ".join(methods[one] for one in linked) or none,
            "other_apps": ", ".join(others) or none,
            "confirmed": words["yes" if user.is_email_confirmed else "no"],
            "location": visitor.location,
            "ip": visitor.ip,
            "device": visitor.device,
            "language": user.language,
        }
        subject = words["subject"].format(app=app_name)
        return {
            "subject": subject,
            "title": subject,
            "text": words["text"].format(name=name),
            "parts": [
                {
                    "title": name,
                    "rows": [
                        [words["fields"][key], (value or words["unknown"])[:1000]]
                        for key, value in said.items()
                    ],
                }
            ],
            "ending": words["ending"],
            "language": language,
            "idempotency_key": f"signup:{user.public_id}",
        }
