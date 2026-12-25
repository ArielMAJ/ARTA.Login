"""
The panel of the apps: who they are, how people log in to them, and their keys. Only for the
accounts in SITE_ADMINS, and everyone else sees a page that doesn't exist.
"""

import re
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, Response
from fastapi.responses import RedirectResponse
from starlette.exceptions import HTTPException

from src.configs.envs import Config
from src.configs.projects import LoginMethod
from src.database.models.app_changes import AppChange
from src.database.models.apps import App, AppKey
from src.database.models.users import User
from src.services.app_service import READY, AppService, WrongApp
from src.services.auth import Login
from src.services.session_service import SessionService
from src.site.pages import render
from src.site.session import ARTA, login_of
from src.utils.auth_util import verify_password_of
from src.utils.rate_limits import PASSWORD

router = APIRouter(prefix="/admin")

Text = Annotated[str, Form(max_length=3000)]
NEWEST = 20


def is_admin(user: User) -> bool:
    """The email has to be confirmed, or anyone could sign up with one of the list."""
    return user.is_email_confirmed and user.email in Config.SITE_ADMINS


async def _admin(request: Request) -> Login:
    login = await login_of(request)
    if not login or not is_admin(login.user):
        raise HTTPException(404)
    return login


async def _unlocked(login: Annotated[Login, Depends(_admin)]) -> Login:
    """Who wrote the password a moment ago, and not only who has this browser."""
    if not await SessionService.is_unlocked(ARTA, login.id):
        raise Locked()
    return login


class Locked(Exception):
    pass


AdminLogin = Annotated[Login, Depends(_admin)]
Admin = Annotated[Login, Depends(_unlocked)]


async def _app(slug: str) -> App:
    app = await App.get(slug=slug)
    if not app:
        raise HTTPException(404)
    return app


AnApp = Annotated[App, Depends(_app)]


async def _remember(login: Login, app: App, what: str, detail: str = "") -> None:
    await AppChange.new(
        app_id=app.id, user_id=login.user.id, what=what, detail=detail[:255]
    )


def _to(app: App, done: str) -> Response:
    return RedirectResponse(f"/admin/apps/{app.slug}?done={done}", 303)


async def _show(
    request: Request, app: App, status: int = 200, problem: str = "", **values
) -> Response:
    changes = await AppChange.get_all(AppChange.app_id == app.id)
    people = {
        user.id: user.email
        for user in await User.get_all(User.id.in_({c.user_id for c in changes}))
    }
    keys = await AppKey.get_all(AppKey.app_id == app.id)
    return render(
        request,
        "admin_app",
        status,
        problem,
        app=app,
        keys=sorted(keys, key=lambda key: key.id),
        methods=list(LoginMethod),
        ready=READY,
        changes=sorted(changes, key=lambda change: -change.id)[:NEWEST],
        people=people,
        **values,
    )


@router.get("/unlock")
async def show_unlock(request: Request, login: AdminLogin) -> Response:
    return render(request, "admin_unlock", user=login.user)


@router.post("/unlock")
async def unlock(request: Request, login: AdminLogin, password: Text = "") -> Response:
    await PASSWORD.consume(str(login.user.id))
    if not await verify_password_of(password.strip(), login.user.password):
        return render(request, "admin_unlock", 401, "password_wrong", user=login.user)
    await SessionService.unlock(ARTA, login.id)
    return RedirectResponse("/admin", 303)


@router.get("")
async def show_all(request: Request, _: Admin) -> Response:
    apps = sorted(await App.get_all(), key=lambda app: app.name.lower())
    return render(request, "admin", apps=apps)


@router.post("/apps")
async def create(
    request: Request, login: Admin, slug: Text = "", name: Text = "", url: Text = ""
) -> Response:
    slug = slug.strip()
    try:
        # The first one takes the accounts from before, and from then on every server needs
        # a key. That is too much for a button: FIRST_APP does it
        if not await App.get_all():
            raise WrongApp("first", "Register the first app with FIRST_APP")
        app, key = await AppService.register(
            slug, name, url, [LoginMethod.PASSWORD.value]
        )
    except WrongApp as wrong:
        apps = sorted(await App.get_all(), key=lambda app: app.name.lower())
        given = {"slug": slug, "name": name, "url": url}
        return render(
            request, "admin", 422, f"app_{wrong.what}", apps=apps, given=given
        )
    await _remember(login, app, "created")
    return await _show(request, app, new_key=key)


@router.get("/apps/{slug}")
async def show_one(request: Request, _: Admin, app: AnApp, done: str = "") -> Response:
    return await _show(request, app, done=done)


@router.post("/apps/{slug}/methods")
async def change_methods(
    request: Request,
    login: Admin,
    app: AnApp,
    methods: Annotated[list[str] | None, Form()] = None,
) -> Response:
    chosen = methods or []
    try:
        if not set(chosen) <= READY:
            raise WrongApp("methods", "This type isn't ready")
        await AppService.set_methods(app.slug, chosen)
    except WrongApp as wrong:
        return await _show(request, app, 422, f"app_{wrong.what}")
    await _remember(login, app, "methods", ", ".join(app.login_methods))
    return _to(app, "saved")


@router.post("/apps/{slug}/details")
async def change_details(
    request: Request,
    login: Admin,
    app: AnApp,
    name: Text = "",
    url: Text = "",
    redirects: Text = "",
    login_url: Text = "",
) -> Response:
    before = (app.name, app.app_url, app.redirect_uris, app.login_url)
    try:
        # All of it is right, or nothing changes
        await AppService.set_details(
            app, name, url, redirects.split(), login_url.strip()
        )
    except WrongApp as wrong:
        given = {
            "name": name,
            "url": url,
            "redirects": redirects,
            "login_url": login_url,
        }
        return await _show(request, app, 422, f"app_{wrong.what}", given=given)
    after = (app.name, app.app_url, app.redirect_uris, app.login_url)
    if before != after:
        await _remember(login, app, "details", app.app_url)
    return _to(app, "saved")


@router.post("/apps/{slug}/active")
async def turn(login: Admin, app: AnApp, on: Text = "") -> Response:
    is_on = on == "yes"
    if app.is_active != is_on:
        await app.update(is_active=is_on)
        await _remember(login, app, "on" if is_on else "off")
    return _to(app, "saved")


@router.post("/apps/{slug}/keys")
async def add_key(request: Request, login: Admin, app: AnApp) -> Response:
    if len(await AppKey.get_all(AppKey.app_id == app.id)) >= 5:
        return await _show(request, app, 422, "app_keys")
    key = await AppService.new_key(app)
    await _remember(login, app, "key_added")
    return await _show(request, app, new_key=key)


@router.post("/apps/{slug}/keys/{key_id}/remove")
async def remove_key(
    request: Request, login: Admin, app: AnApp, key_id: int
) -> Response:
    keys = await AppKey.get_all(AppKey.app_id == app.id)
    found = next((key for key in keys if key.id == key_id), None)
    if not found:
        raise HTTPException(404)
    if len(keys) == 1:
        return await _show(request, app, 422, "app_last_key")
    await found.delete()
    await _remember(login, app, "key_removed", f"{found.created_at:%Y-%m-%d}")
    return _to(app, "saved")


PAGE = re.compile(r"/admin/apps/([a-z0-9-]{1,40})")


def page_of(path: str) -> str | None:
    """The page of an app, for who changes the language in it."""
    found = PAGE.match(path)
    return f"/admin/apps/{found[1]}" if found else None
