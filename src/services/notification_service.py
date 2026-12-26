from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from loguru import logger

from src.configs.envs import Config
from src.configs.projects import Project
from src.exceptions.http_exceptions import (
    EmailNotSentException,
    EmailsNotAvailableException,
)

TIMEOUT_SECONDS = 40


@dataclass(frozen=True)
class Settings:
    url: str
    api_key: str
    app_url: str


class NotificationService:
    """
    Asks ARTA.Notifications to send emails. It is optional: without it, accounts don't
    need to confirm their emails, and passwords can't be reset.
    """

    @staticmethod
    def settings_of(project: Project) -> Settings | None:
        """None when this project sends no emails."""
        common = Config.NOTIFICATIONS
        api_key = project.notifications_api_key or common.API_KEY
        app_url = project.app_url or common.APP_URL
        if not (common.URL and api_key and app_url):
            return None
        return Settings(common.URL, api_key, app_url)

    @staticmethod
    async def require_working() -> None:
        """Fails when the service doesn't answer, before anything is known of who asks."""
        settings = Config.NOTIFICATIONS
        headers = {}
        if settings.BYPASS_SECRET:
            headers["x-vercel-protection-bypass"] = settings.BYPASS_SECRET
        try:
            async with httpx.AsyncClient(
                transport=httpx.AsyncHTTPTransport(retries=2), timeout=TIMEOUT_SECONDS
            ) as client:
                response = await client.get(f"{settings.URL}/health", headers=headers)
            if response.status_code == 200:
                return
            problem = str(response.status_code)
        except httpx.HTTPError as error:
            problem = type(error).__name__
        logger.error(f"ARTA.Notifications isn't working: {problem}")
        raise EmailNotSentException()

    @classmethod
    async def send(
        cls,
        project: Project,
        template: str,
        to: str,
        name: str,
        page: str | None,
        expires_in_minutes: int | None,
        language: str | None,
        **more: Any,
    ) -> None:
        """
        Fails if the email wasn't sent. Its link opens a page of the app of the project,
        and is never logged.
        """
        settings = cls.settings_of(project)
        if not settings:
            raise EmailsNotAvailableException()
        body = {
            "template": template,
            "to": to,
            "name": name,
            "link": None if page is None else f"{settings.app_url}/{page}",
            "expires_in_minutes": expires_in_minutes,
            "idempotency_key": str(uuid4()),
            **more,
        }
        if language:
            body["language"] = language
        if project.app_id and not project.notifications_api_key:
            # One key sends the emails of every app, each with its name and address
            parts = urlsplit(settings.app_url)
            url = f"{parts.scheme}://{parts.netloc}"
            name = "".join(mark for mark in project.name if mark not in '<>"')
            body["app"] = {"name": name[:60], "url": url}
        headers = {"API-KEY": settings.api_key}
        if Config.NOTIFICATIONS.BYPASS_SECRET:
            headers["x-vercel-protection-bypass"] = Config.NOTIFICATIONS.BYPASS_SECRET
        try:
            async with httpx.AsyncClient(
                # Tries again only when it couldn't connect
                transport=httpx.AsyncHTTPTransport(retries=2),
                timeout=TIMEOUT_SECONDS,
            ) as client:
                response = await client.post(
                    f"{settings.url}/emails", json=body, headers=headers
                )
        except httpx.HTTPError as error:
            logger.error(f"Email {template} wasn't sent: {type(error).__name__}")
            raise EmailNotSentException() from None
        if response.status_code != 200:
            logger.error(f"Email {template} wasn't sent: {response.status_code}")
            raise EmailNotSentException(too_many=response.status_code == 429)
