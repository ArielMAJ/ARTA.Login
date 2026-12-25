from fastapi import APIRouter, Response, status
from fastapi_async_sqlalchemy import db
from loguru import logger
from sqlalchemy import text

from src.services.session_service import SessionService

router = APIRouter()


@router.get("/health")
def health() -> None:
    """
    Checks the health of the project.

    It returns 200 if the project is healthy.
    """


@router.get("/ready")
async def ready(response: Response) -> dict[str, bool]:
    """If what this depends on works. Without any of them nobody can log in."""
    try:
        await db.session.execute(text("select 1"))
        database = True
    except Exception as error:
        logger.error(f"Database failed: {type(error).__name__}")
        database = False
    sessions = await SessionService.is_available()
    if not (database and sessions):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"database": database, "sessions": sessions}
