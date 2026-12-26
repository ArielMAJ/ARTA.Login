"""
Emails to who takes care of the platform, which the backoffice turns on and off. Without
an address, they go to the one in ARTA.Notifications.
"""

from datetime import datetime
from typing import Any

import httpx
from fastapi_async_sqlalchemy import db
from loguru import logger
from sqlalchemy.dialects.postgresql import insert

from src.configs.envs import Config
from src.database.models.switches import Switch
from src.languages import DEFAULT, LANGUAGES

TIMEOUT_SECONDS = 30
LONGEST = 1000
SENDER = "ARTA SSO"


async def _post(url: str, body: dict, headers: dict[str, str]) -> httpx.Response:
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        return await client.post(url, json=body, headers=headers)


class OwnerService:
    @staticmethod
    def has_emails() -> bool:
        return bool(Config.NOTIFICATIONS.URL and Config.NOTIFICATIONS.API_KEY)

    @staticmethod
    async def is_on(name: str) -> bool:
        """On until someone turns it off."""
        switch = await Switch.get(name=name)
        return switch is None or switch.is_on

    @staticmethod
    async def turn(name: str, is_on: bool, by: str) -> None:
        now = datetime.now().astimezone()
        changed = {"is_on": is_on, "changed_by": by, "updated_at": now}
        await db.session.execute(
            insert(Switch)
            .values(name=name, created_at=now, **changed)
            .on_conflict_do_update(index_elements=[Switch.name], set_=changed)
        )

    @staticmethod
    def words() -> dict[str, Any]:
        return LANGUAGES.get(Config.OWNER_LANGUAGE, LANGUAGES[DEFAULT])

    @classmethod
    async def send(
        cls, subject: str, text: str, title: str, said: dict[str, str | None], key: str
    ) -> bool:
        """If it went. `said` is by the names of the fields in the languages."""
        settings, words = Config.NOTIFICATIONS, cls.words()
        rows = [
            [words["fields"][name], (value or words["unknown"])[:LONGEST]]
            for name, value in said.items()
        ]
        body = {
            "sender": SENDER,
            "subject": subject,
            "title": subject,
            "text": text,
            "parts": [{"title": title, "rows": rows}],
            "ending": words["ending"],
            "language": words["code"],
            "idempotency_key": key,
        }
        headers = {"API-KEY": settings.API_KEY}
        if settings.BYPASS_SECRET:
            headers["x-vercel-protection-bypass"] = settings.BYPASS_SECRET
        try:
            response = await _post(f"{settings.URL}/reports", body, headers)
        except httpx.HTTPError as error:
            logger.error(f"Email to the owner wasn't sent: {type(error).__name__}")
            return False
        if not response.is_success:
            logger.error(f"Email to the owner wasn't sent: {response.status_code}")
        return response.is_success
