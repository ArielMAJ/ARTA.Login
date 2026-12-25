import re
import secrets
from urllib.parse import urlsplit

from fastapi_async_sqlalchemy import db
from sqlalchemy import exists, func, select, update

from src.configs.projects import LoginMethod, Project, find_project, hash_key
from src.database.models.apps import App, AppKey
from src.database.models.users import User

METHODS = tuple(LoginMethod)
RESERVED = {"default", "arta"}
"""Of the logins that are of no app"""
LOCAL_HOSTS = {"localhost", "127.0.0.1"}


class AppService:
    @staticmethod
    async def project_of(api_key: str, settings: tuple[Project, ...]) -> Project | None:
        """
        Whose key it is. The apps are in the database, and the older ones in the settings.
        Without a key it is only possible while there is no app at all.
        """
        app = await App.get_by_key(hash_key(api_key)) if api_key else None
        if app:
            return app.as_project()
        if not settings and await AppService._has_any():
            return None
        return find_project(settings, api_key)

    @staticmethod
    async def _has_any() -> bool:
        """Also the ones that are off, or turning off the last one would open the door."""
        return bool(await db.session.scalar(select(exists(select(App.id)))))

    @staticmethod
    async def register(
        slug: str,
        name: str,
        app_url: str,
        methods: list[str],
        take_accounts: bool = False,
    ) -> tuple[App, str]:
        """Returns its key too, which can't be seen again."""
        if not re.fullmatch(r"[a-z0-9-]{1,40}", slug) or slug in RESERVED:
            raise ValueError("The id has only lowercase letters, digits and hyphens")
        if not 1 <= len(name.strip()) <= 60:
            raise ValueError("The name has 1 to 60 characters")
        if await App.get(slug=slug):
            raise ValueError(f"There is already an app {slug}")
        app = await App.new(
            slug=slug,
            name=name.strip(),
            app_url=_site(app_url),
            login_methods=_methods(methods),
        )
        if take_accounts:
            await AppService._take_accounts(app)
        return app, await AppService.new_key(app)

    @staticmethod
    async def _take_accounts(app: App) -> None:
        """
        The accounts from before the apps become accounts of this one, with the same
        numbers, so that the app still knows whose each thing is.
        """
        if await db.session.scalar(select(func.count(App.id))) != 1:
            raise ValueError("Only the first app can take the accounts from before")
        await db.session.execute(
            update(User).where(User.app_id.is_(None)).values(app_id=app.id)
        )

    @staticmethod
    async def new_key(app: App) -> str:
        key = f"login_{secrets.token_urlsafe(32)}"
        await AppKey.new(app_id=app.id, key_hash=hash_key(key))
        return key

    @staticmethod
    async def set_methods(slug: str, methods: list[str]) -> App:
        app = await App.get(slug=slug)
        if not app:
            raise ValueError(f"There is no app {slug}")
        await app.update(login_methods=_methods(methods))
        return app


def _methods(methods: list[str]) -> list[str]:
    wrong = set(methods) - set(METHODS)
    if wrong or not methods:
        raise ValueError(f"Choose at least one of: {', '.join(METHODS)}")
    return [method.value for method in METHODS if method in methods]


def _site(url: str) -> str:
    """The links of the emails go there, so it is only a site, with HTTPS."""
    parts = urlsplit(url.strip())
    is_local = parts.scheme == "http" and parts.hostname in LOCAL_HOSTS
    site = f"{parts.scheme}://{parts.netloc}"
    if (
        not (parts.scheme == "https" or is_local)
        or not parts.hostname
        or parts.username is not None
        or url.strip().rstrip("/") != site
    ):
        raise ValueError("The address is like https://app.example.com")
    return site
