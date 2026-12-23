from uuid import uuid4

import httpx
from loguru import logger

from src.configs.envs import Config
from src.exceptions.http_exceptions import EmailNotSentException

TIMEOUT_SECONDS = 40


class NotificationService:
    """
    Asks ARTA.Notifications to send emails. It is optional: without it, accounts don't
    need to confirm their emails, and passwords can't be reset.
    """

    @staticmethod
    async def send(
        template: str, to: str, name: str, link: str, expires_in_minutes: int | None
    ) -> None:
        """Fails if the email wasn't sent. Never logs the link."""
        settings = Config.NOTIFICATIONS
        body = {
            "template": template,
            "to": to,
            "name": name,
            "link": link,
            "expires_in_minutes": expires_in_minutes,
            "idempotency_key": str(uuid4()),
        }
        headers = {"API-KEY": settings.API_KEY}
        if settings.BYPASS_SECRET:
            headers["x-vercel-protection-bypass"] = settings.BYPASS_SECRET
        try:
            async with httpx.AsyncClient(
                # Tries again only when it couldn't connect
                transport=httpx.AsyncHTTPTransport(retries=2),
                timeout=TIMEOUT_SECONDS,
            ) as client:
                response = await client.post(
                    f"{settings.URL}/emails", json=body, headers=headers
                )
        except httpx.HTTPError as error:
            logger.error(f"Email {template} wasn't sent: {type(error).__name__}")
            raise EmailNotSentException() from None
        if response.status_code != 200:
            logger.error(f"Email {template} wasn't sent: {response.status_code}")
            raise EmailNotSentException(too_many=response.status_code == 429)
