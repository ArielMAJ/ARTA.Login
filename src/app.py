from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi_async_sqlalchemy import SQLAlchemyMiddleware
from loguru import logger

from src.configs.envs import Config
from src.configs.loguru import logger_config
from src.configs.secret_key import is_weak
from src.entrypoints import router
from src.middlewares.logger_middleware import LoggerMiddleware
from src.middlewares.size_limit_middleware import SizeLimitMiddleware

APP_ROOT = Path(__file__).parent
logger.configure(**logger_config())


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("starting up")
    if is_weak(Config.AUTH.SECRET_KEY):
        logger.error("SECRET_KEY is missing or short")
    yield
    logger.info("shutting down")


def get_app() -> FastAPI:
    """
    Get FastAPI application.

    This is the main constructor of an application.

    :return: application.
    """
    # Only other services call this one, never a browser, so it has no CORS headers.
    # The documentation is only for development.
    _app = FastAPI(
        openapi_url="/openapi.json" if Config.ENABLE_DOCS else None,
        title="fastapi-backend-template",
        description="FastAPI backend template.",
        lifespan=lifespan,
        # default_response_class=JSONResponse,
    )

    _app.add_middleware(
        SQLAlchemyMiddleware,
        db_url=Config.DATABASE.DB_URL,
        engine_args=Config.DATABASE.ENGINE_ARGS,
        commit_on_exit=True,
    )
    _app.add_middleware(
        LoggerMiddleware,
        logger=logger,
    )
    _app.add_middleware(SizeLimitMiddleware)
    _app.include_router(router=router)
    return _app
