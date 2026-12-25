from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from fastapi_async_sqlalchemy import SQLAlchemyMiddleware
from loguru import logger
from starlette.exceptions import HTTPException

from src.app import lifespan
from src.configs.envs import Config
from src.entrypoints import monitoring
from src.middlewares.logger_middleware import LoggerMiddleware
from src.middlewares.size_limit_middleware import SizeLimitMiddleware
from src.site.pages import FOLDER, HEADERS, render
from src.site.routes import router
from src.utils.rate_limits import SITE_REQUESTS, address_of


def get_site() -> FastAPI:
    if not Config.SITE_URL:
        raise RuntimeError("SITE_URL is missing")
    site = FastAPI(title="ARTA.SSO site", openapi_url=None, lifespan=lifespan)

    @site.middleware("http")
    async def protect(request: Request, call_next) -> Response:
        is_static = request.url.path.startswith("/static/")
        response = await _refuse(request) if not is_static else None
        response = response or await call_next(request)
        response.headers.update(HEADERS)
        response.headers["Cache-Control"] = (
            "public, max-age=3600" if is_static else "no-store"
        )
        return response

    site.add_middleware(
        SQLAlchemyMiddleware,
        db_url=Config.DATABASE.DB_URL,
        engine_args=Config.DATABASE.ENGINE_ARGS,
        commit_on_exit=True,
    )
    site.add_middleware(LoggerMiddleware, logger=logger)
    site.add_middleware(SizeLimitMiddleware)
    site.mount("/static", StaticFiles(directory=FOLDER / "static"), name="static")
    site.include_router(monitoring.router)
    site.include_router(router)

    @site.exception_handler(HTTPException)
    async def show_error(request: Request, error: HTTPException) -> Response:
        if error.status_code in (
            status.HTTP_404_NOT_FOUND,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        ):
            return render(request, "message", 404, missing=True)
        problem = "unavailable" if error.status_code >= 500 else "origin"
        return render(request, "message", error.status_code, problem)

    @site.exception_handler(RequestValidationError)
    async def show_wrong_form(request: Request, _: RequestValidationError) -> Response:
        return render(request, "message", 422, "origin")

    @site.exception_handler(Exception)
    async def show_failure(request: Request, _: Exception) -> Response:
        response = render(request, "message", 500, "unavailable")
        response.headers.update({**HEADERS, "Cache-Control": "no-store"})
        return response

    return site


async def _refuse(request: Request) -> Response | None:
    """Too many requests, and forms that another site sends in the name of the person."""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get("origin") != Config.SITE_URL:
            return render(request, "message", 403, "origin")
    try:
        await SITE_REQUESTS.consume(address_of(request))
    except HTTPException as error:
        response = render(request, "message", 429, "too_many")
        response.headers.update(error.headers or {})
        return response
    return None
