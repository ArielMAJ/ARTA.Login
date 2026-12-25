import re
import secrets
from urllib.parse import urlsplit

from fastapi_async_sqlalchemy import db
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import exists, func, select, update

from src.configs.projects import LoginMethod, Project, find_project, hash_key
from src.database.models.apps import App, AppKey
from src.database.models.users import User

METHODS = tuple(LoginMethod)
READY = {LoginMethod.PASSWORD.value, LoginMethod.ARTA.value}
"""The ones that work. The others are waiting for their keys"""
RESERVED = {"default", "arta"}
"""Of the logins that are of no app"""
LOCAL_HOSTS = {"localhost", "127.0.0.1"}


class WrongApp(ValueError):
    """What is wrong is a name, for the panel to say it in the language of the person."""

    def __init__(self, what: str, text: str):
        super().__init__(text)
        self.what = what


class FirstApp(BaseModel):
    """In the settings, with the hash of its key, so that nothing there is a secret."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    slug: str
    name: str
    app_url: str
    login_methods: list[str]
    redirect_uris: list[str] = []
    login_url: str | None = None
    key_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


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
        key_hash: str | None = None,
    ) -> tuple[App, str]:
        """
        Returns its key too, which can't be seen again. It is empty when whoever registers
        made the key, and only its hash came here.
        """
        if not re.fullmatch(r"[a-z0-9-]{1,40}", slug) or slug in RESERVED:
            raise WrongApp(
                "id", "The id has only lowercase letters, digits and hyphens"
            )
        if await App.get(slug=slug):
            raise WrongApp("exists", f"There is already an app {slug}")
        app = await App.new(
            slug=slug,
            name=_name(name),
            app_url=_site(app_url),
            login_methods=_methods(methods),
        )
        if take_accounts:
            await AppService._take_accounts(app)
        if key_hash:
            await AppKey.new(app_id=app.id, key_hash=key_hash)
            return app, ""
        return app, await AppService.new_key(app)

    @staticmethod
    async def register_first(settings: str) -> None:
        """
        Once, with the accounts from before. If it can't, everything stays as it was, so
        that people can still log in.
        """
        if not settings.strip():
            return
        try:
            async with db(commit_on_exit=True):
                if await AppService._has_any():
                    return
                first = FirstApp.model_validate_json(settings)
                app, _ = await AppService.register(
                    first.slug,
                    first.name,
                    first.app_url,
                    first.login_methods,
                    take_accounts=True,
                    key_hash=first.key_sha256,
                )
                await AppService.set_redirects(app, first.redirect_uris)
                await AppService.set_login_url(app, first.login_url)
            logger.info(f"First app registered: {first.slug}")
        except Exception as error:
            # Also when another instance did it at the same time
            logger.error(f"First app not registered: {type(error).__name__}")

    @staticmethod
    async def _take_accounts(app: App) -> None:
        """
        The accounts from before the apps become accounts of this one, with the same
        numbers, so that the app still knows whose each thing is.
        """
        if await db.session.scalar(select(func.count(App.id))) != 1:
            raise WrongApp(
                "first", "Only the first app can take the accounts from before"
            )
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
            raise WrongApp("id", f"There is no app {slug}")
        await app.update(login_methods=_methods(methods))
        return app

    @staticmethod
    async def set_redirects(app: App, uris: list[str]) -> None:
        await app.update(redirect_uris=_redirects(uris))

    @staticmethod
    async def set_login_url(app: App, url: str | None) -> None:
        await app.update(login_url=_login_url(app.app_url, url))

    @staticmethod
    async def set_details(
        app: App, name: str, app_url: str, redirects: list[str], login_url: str
    ) -> None:
        """All of it is checked before anything changes."""
        site = _site(app_url)
        await app.update(
            name=_name(name),
            app_url=site,
            redirect_uris=_redirects(redirects),
            login_url=_login_url(site, login_url),
        )


def _redirects(uris: list[str]) -> list[str]:
    if len(uris) > 10:
        raise WrongApp("redirects", "An app has at most 10 of these addresses")
    return [_redirect(uri) for uri in uris]


def _login_url(site: str, url: str | None) -> str | None:
    if url and (not url.startswith(f"{site}/") or not _is_plain(url)):
        raise WrongApp("login_url", "The page that begins the login is in the app")
    return url or None


def _name(name: str) -> str:
    if not re.fullmatch(r"[^\x00-\x1f<>\"]{1,60}", name.strip()):
        raise WrongApp("name", "The name has 1 to 60 characters")
    return name.strip()


def _is_plain(url: str) -> bool:
    return len(url) <= 255 and bool(re.fullmatch(r"[A-Za-z0-9._~:/?=&%+-]+", url))


def _redirect(uri: str) -> str:
    """
    A site with HTTPS, this computer, or an app of a phone, whose scheme is a domain of who
    made it, such as `com.example.app:/login` (RFC 8252).
    """
    parts = urlsplit(uri)
    is_site = parts.scheme == "https" and bool(parts.hostname)
    is_local = parts.scheme == "http" and parts.hostname in LOCAL_HOSTS
    is_phone = "." in parts.scheme and not parts.netloc and parts.path.startswith("/")
    if not (is_site or is_local or is_phone) or not _is_plain(uri):
        raise WrongApp(
            "redirects", "Use https://app.example.com/login or com.example.app:/login"
        )
    return uri


def _methods(methods: list[str]) -> list[str]:
    wrong = set(methods) - set(METHODS)
    if wrong or not methods:
        raise WrongApp("methods", f"Choose at least one of: {', '.join(METHODS)}")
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
        raise WrongApp("url", "The address is like https://app.example.com")
    return site
