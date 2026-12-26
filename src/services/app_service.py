import re
import secrets
from urllib.parse import urlsplit

from fastapi_async_sqlalchemy import db
from sqlalchemy import exists, select

from src.configs.projects import LoginMethod, Project, find_project, hash_key
from src.database.models.apps import App, AppKey
from src.services.provider_service import announced

METHODS = tuple(LoginMethod)
WITH_REDIRECT = {
    LoginMethod.ARTA.value,
    LoginMethod.GOOGLE.value,
    LoginMethod.APPLE.value,
    LoginMethod.GITHUB.value,
}
"""The ones that leave the app, and come back to one of its addresses"""
RESERVED = {"default", "arta"}
"""Of the logins that are of no app"""
LOCAL_HOSTS = {"localhost", "127.0.0.1"}


class WrongApp(ValueError):
    """What is wrong is a name, for the backoffice to say it in the language of the person."""

    def __init__(self, what: str, text: str):
        super().__init__(text)
        self.what = what


def ready() -> set[str]:
    """The ones that work. The others are waiting for their keys."""
    return {LoginMethod.PASSWORD.value, LoginMethod.ARTA.value, *announced()}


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
        if key_hash:
            if not re.fullmatch(r"[0-9a-f]{64}", key_hash):
                raise WrongApp("key", "Write the SHA-256 of the key, not the key")
            await AppKey.new(app_id=app.id, key_hash=key_hash)
            return app, ""
        return app, await AppService.new_key(app)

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
