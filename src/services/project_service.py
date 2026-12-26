"""
What the backoffice changes in the apps. All of it is written in the history, with who did
it.
"""

from uuid import UUID

from fastapi_async_sqlalchemy import db
from sqlalchemy import or_, select

from src.configs.projects import LoginMethod, WhoEnters
from src.database.models.app_changes import AppChange
from src.database.models.apps import App, AppKey
from src.database.models.users import User
from src.schemas.projects import (
    Access,
    AccountOut,
    ChangeOut,
    KeyOut,
    NewKeyOut,
    ProjectChange,
    ProjectIn,
    ProjectOut,
)
from src.services.access_service import (
    MOST_EMAILS,
    MOST_PEOPLE,
    AccessService,
    clean_emails,
)
from src.services.app_service import WITH_REDIRECT, AppService, WrongApp, ready
from src.services.session_service import SessionService

MOST_KEYS = 5
NEWEST = 20
MOST_ACCOUNTS = 50


class ProjectService:
    @staticmethod
    async def all() -> list[ProjectOut]:
        keys: dict[int, list[AppKey]] = {}
        for key in sorted(await AppKey.get_all(), key=lambda key: key.id):
            keys.setdefault(key.app_id, []).append(key)
        apps = sorted(await App.get_all(), key=lambda app: app.slug)
        accounts = await AccessService.accounts_of([app.as_project() for app in apps])
        return [
            ProjectOut(
                id=app.slug,
                name=app.name,
                url=app.app_url,
                is_active=app.is_active,
                methods=app.login_methods,
                ready=[method.value for method in LoginMethod if method in ready()],
                redirects=app.redirect_uris,
                login_url=app.login_url or "",
                access=Access(
                    who_registers=app.who_registers,
                    who_enters=app.who_enters,
                    emails=app.allowed_emails,
                    max_accounts=app.max_accounts,
                    max_online=app.max_online,
                ),
                accounts=accounts[app.id],
                online=await SessionService.online(app.as_project()),
                keys=[_key(key) for key in keys.get(app.id, [])],
            )
            for app in apps
        ]

    @staticmethod
    async def accounts(app: App, ids: list[int], email: str) -> list[AccountOut]:
        """Only of this app, also when an id is of another one."""
        which = []
        if ids:
            which.append(User.id.in_(ids))
        if email:
            which.append(User.email.icontains(email, autoescape=True))
        if not which:
            return []
        found = await db.session.scalars(
            select(User)
            .where(User.app_id == app.id, or_(*which))
            .order_by(User.email)
            .limit(len(ids) + (MOST_ACCOUNTS if email else 0))
        )
        return [AccountOut.model_validate(user) for user in found.unique()]

    @staticmethod
    async def add(new: ProjectIn) -> NewKeyOut:
        # From the first one on, every server needs a key
        if not await App.get_all():
            raise WrongApp("first", "Register the first app with the command")
        app, key = await AppService.register(
            new.id, new.name, new.url, [LoginMethod.PASSWORD.value]
        )
        await _remember(app, new.by, "created")
        return await _new_key(app, key)

    @staticmethod
    async def change(app: App, new: ProjectChange) -> None:
        """All of it is right, or nothing changes."""
        # Before anything is saved
        if not new.methods or not set(new.methods) <= ready():
            raise WrongApp("methods", "Choose at least one type that is ready")
        redirects = [uri.strip() for uri in new.redirects if uri.strip()]
        if WITH_REDIRECT & set(new.methods) and not redirects:
            raise WrongApp("redirects", "These logins have nowhere to go back to")
        access = _checked(new.access) if new.access else {}
        methods = list(app.login_methods)
        details = (app.name, app.app_url, app.redirect_uris, app.login_url)
        await AppService.set_details(
            app, new.name, new.url, redirects, new.login_url.strip()
        )
        await AppService.set_methods(app.slug, new.methods)
        if methods != app.login_methods:
            await _remember(app, new.by, "methods", ", ".join(app.login_methods))
        if details != (app.name, app.app_url, app.redirect_uris, app.login_url):
            await _remember(app, new.by, "details", app.app_url)
        if any(getattr(app, name) != value for name, value in access.items()):
            await app.update(**access)
            await _remember(app, new.by, "access")
            await _give_places_back(app)

    @staticmethod
    async def turn(app: App, is_active: bool, by: str) -> None:
        if app.is_active != is_active:
            await app.update(is_active=is_active)
            await _remember(app, by, "on" if is_active else "off")

    @staticmethod
    async def add_key(app: App, by: str) -> NewKeyOut:
        if len(await AppKey.get_all(AppKey.app_id == app.id)) >= MOST_KEYS:
            raise WrongApp("keys", f"An app has at most {MOST_KEYS} keys")
        key = await AppService.new_key(app)
        await _remember(app, by, "key_added")
        return await _new_key(app, key)

    @staticmethod
    async def revoke_key(app: App, key_id: int, by: str) -> bool:
        """False when it isn't of this app."""
        keys = await AppKey.get_all(AppKey.app_id == app.id)
        found = next((key for key in keys if key.id == key_id), None)
        if not found:
            return False
        if len(keys) == 1:
            raise WrongApp("last_key", "Create another key first")
        await found.delete()
        await _remember(app, by, "key_removed", f"{found.created_at:%Y-%m-%d}")
        return True

    @staticmethod
    async def changes(app: App) -> list[ChangeOut]:
        changes = await AppChange.get_all(AppChange.app_id == app.id)
        newest = sorted(changes, key=lambda change: -change.id)[:NEWEST]
        ids = {change.user_id for change in newest}
        names = {user.id: user.name for user in await User.get_all(User.id.in_(ids))}
        return [
            ChangeOut(
                what=change.what,
                detail=change.detail,
                by=names.get(change.user_id, ""),
                at=change.created_at,
            )
            for change in newest
        ]


async def _give_places_back(app: App) -> None:
    """Who left the list doesn't take the place of who is in it."""
    project = app.as_project()
    if project.who_enters is WhoEnters.EVERYONE:
        return
    ids = await SessionService.who_is_online(project)
    people = await User.get_all(User.id.in_(ids)) if ids else []
    left = [one.id for one in people if not AccessService.can_enter(project, one.email)]
    await SessionService.give_places_back(project, left)


def _checked(new: Access) -> dict:
    try:
        emails = clean_emails(new.emails)
    except ValueError:
        raise WrongApp("emails", "One of these isn't an email") from None
    uses_list = "list" in (new.who_registers, new.who_enters)
    # Without anyone in it, nobody would get in, which has a choice of its own
    if len(emails) > MOST_EMAILS or (uses_list and not emails):
        raise WrongApp("emails", f"Write from 1 to {MOST_EMAILS} emails")
    limits = ((new.max_accounts, 0), (new.max_online, 1))
    if any(m is not None and not least <= m <= MOST_PEOPLE for m, least in limits):
        raise WrongApp("limits", "This limit is not a possible number of people")
    return {
        "who_registers": new.who_registers.value,
        "who_enters": new.who_enters.value,
        "allowed_emails": emails,
        "max_accounts": new.max_accounts,
        "max_online": new.max_online,
    }


def _key(key: AppKey) -> KeyOut:
    return KeyOut(id=key.id, created_at=key.created_at)


async def _new_key(app: App, key: str) -> NewKeyOut:
    made = max(await AppKey.get_all(AppKey.app_id == app.id), key=lambda key: key.id)
    return NewKeyOut(**_key(made).model_dump(), key=key)


async def _remember(app: App, by: str, what: str, detail: str = "") -> None:
    try:
        public_id = UUID(by.removeprefix("arta:"))
    except ValueError:
        public_id = None
    user = await User.get(public_id=public_id) if public_id else None
    # Only an ARTA account manages the apps, never one of an app
    who = user.id if user and user.app_id is None else None
    await AppChange.new(app_id=app.id, user_id=who, what=what, detail=detail[:255])
    await db.session.flush()
