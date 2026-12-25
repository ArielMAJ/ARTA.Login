from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi_async_sqlalchemy import db
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from src.configs.envs import Config
from src.configs.projects import LoginMethod, Project
from src.database.models.apps import App
from src.database.models.users import User
from src.exceptions.http_exceptions import (
    CredentialsException,
    InvalidLinkException,
    UserAlreadyRegistereException,
)
from src.schemas.auth import EmailIn, LinkToken, NewPassword
from src.schemas.user import UserRegister
from src.services.auth import AuthService, Login
from src.services.email_link_service import EmailLinkService
from src.services.session_service import SessionService
from src.services.user_service import UserService
from src.site.pages import LANGUAGE_COOKIE, WORDS, language_of, render
from src.utils.rate_limits import (
    CONFIRMATION,
    LOGIN,
    RESET,
    SITE_ACCOUNTS,
    SITE_TRIES,
    address_of,
)

router = APIRouter()

ARTA = Project(id="arta", app_url=Config.SITE_URL, one_login=False)
"""The accounts that are of no app. A person can be logged in on many devices"""
COOKIE = "__Host-arta" if Config.SITE_URL.startswith("https://") else "arta"
"""With this prefix, browsers refuse one that another subdomain tries to put here"""
YEAR = 365 * 24 * 60 * 60

Text = Annotated[str, Form(max_length=300)]


async def login_of(request: Request) -> Login | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    try:
        return await AuthService.login_of(ARTA, token)
    except CredentialsException:
        return None


def go_to(path: str) -> Response:
    return RedirectResponse(path, 303)


def problem_of(error: Exception) -> tuple[str, int]:
    """Which text explains it, without saying what happened inside."""
    match error:
        case ValidationError():
            field = str(error.errors()[0]["loc"][0])
            return (field if field in ("name", "email") else "password"), 422
        case CredentialsException():
            return "credentials", 401
        case UserAlreadyRegistereException():
            return "taken", 400
        case InvalidLinkException():
            return "link", 400
        case HTTPException(status_code=429):
            return "too_many", 429
        case HTTPException():
            return "unavailable", 503
    raise error


PROBLEMS = (ValidationError, HTTPException)


async def apps_page(
    request: Request, user: User, status: int = 200, problem: str = "", **values: Any
) -> Response:
    apps = [
        app
        for app in await App.get_all(App.is_active)
        if LoginMethod.ARTA in app.login_methods
    ]
    apps.sort(key=lambda app: app.name.lower())
    return render(request, "apps", status, problem, user=user, apps=apps, **values)


async def enter(email: str, password: str) -> Response:
    username = email.strip().lower()
    if "\0" in username:
        raise CredentialsException()
    await LOGIN.consume(f"{ARTA.id} {username}")
    # The spaces around it are also left out when it is chosen
    user = await AuthService.authenticate_user(ARTA, username, password.strip())
    if not user:
        raise CredentialsException()
    token, _ = await AuthService.start_session(ARTA, user)
    response = go_to("/")
    response.set_cookie(
        COOKIE,
        token,
        max_age=ARTA.max_minutes * 60,
        path="/",
        secure=COOKIE.startswith("__Host-"),
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/")
async def show_apps(request: Request, sent: bool = False) -> Response:
    login = await login_of(request)
    if not login:
        return go_to("/login")
    await UserService(ARTA).remember_language(login.user, language_of(request))
    return await apps_page(request, login.user, sent=sent)


@router.get("/login")
async def show_login(request: Request, changed: bool = False) -> Response:
    if await login_of(request):
        return go_to("/")
    return render(request, "login", changed=changed)


@router.post("/login")
async def log_in(request: Request, email: Text = "", password: Text = "") -> Response:
    try:
        await SITE_TRIES.consume(address_of(request))
        return await enter(email, password)
    except PROBLEMS as error:
        problem, status = problem_of(error)
        return render(request, "login", status, problem, email=email)


@router.get("/signup")
async def show_signup(request: Request) -> Response:
    if await login_of(request):
        return go_to("/")
    return render(request, "signup")


@router.post("/signup")
async def sign_up(
    request: Request, name: Text = "", email: Text = "", password: Text = ""
) -> Response:
    try:
        await SITE_TRIES.consume(address_of(request))
        account = UserRegister(name=name, email=email, password=password)
        await SITE_ACCOUNTS.consume(address_of(request))
        await UserService(ARTA).create_default_user(account, language_of(request))
        return await enter(account.email, account.password)
    except IntegrityError:
        # Someone created the same one at the same time
        await db.session.rollback()
        return render(request, "signup", 400, "taken", name=name, email=email)
    except PROBLEMS as error:
        problem, status = problem_of(error)
        return render(request, "signup", status, problem, name=name, email=email)


@router.post("/logout")
async def log_out(request: Request) -> Response:
    login = await login_of(request)
    if login:
        await SessionService.end(ARTA, login.user.id, login.id)
    response = go_to("/login")
    response.delete_cookie(COOKIE, path="/", secure=COOKIE.startswith("__Host-"))
    return response


@router.get("/forgot-password")
async def show_forgot(request: Request) -> Response:
    return render(request, "forgot")


@router.post("/forgot-password")
async def forgot(request: Request, email: Text = "") -> Response:
    try:
        await SITE_TRIES.consume(address_of(request))
        address = EmailIn(email=email).email
        await RESET.consume(f"{ARTA.id} {address}")
        await EmailLinkService.request_reset(ARTA, address, language_of(request))
        return render(request, "forgot", sent=True)
    except PROBLEMS as error:
        problem, status = problem_of(error)
        return render(request, "forgot", status, problem, email=email)


@router.get("/reset-password")
async def show_reset(request: Request) -> Response:
    return render(request, "reset")


@router.post("/reset-password")
async def reset(request: Request, token: Text = "", password: Text = "") -> Response:
    try:
        await SITE_TRIES.consume(address_of(request))
        new = NewPassword(token=token, password=password)
        await EmailLinkService.reset(
            ARTA, new.token, new.password, language_of(request)
        )
        return go_to("/login?changed=true")
    except PROBLEMS as error:
        problem, status = problem_of(error)
        return render(request, "reset", status, problem, token=token)


@router.get("/confirm-email")
async def show_confirm(request: Request) -> Response:
    """Only the button of the page confirms it, as mail scanners open the links."""
    return render(request, "confirm")


@router.post("/confirm-email")
async def confirm(request: Request, token: Text = "") -> Response:
    try:
        await SITE_TRIES.consume(address_of(request))
        await EmailLinkService.confirm(ARTA, LinkToken(token=token).token)
        return render(request, "confirm", done=True)
    except ValidationError:
        return render(request, "confirm", 400, "link", failed=True)
    except HTTPException as error:
        problem, status = problem_of(error)
        return render(request, "confirm", status, problem, failed=True)


@router.post("/send-confirmation")
async def send_confirmation(request: Request) -> Response:
    login = await login_of(request)
    if not login:
        return go_to("/login")
    try:
        await CONFIRMATION.consume(str(login.user.id))
        await EmailLinkService.send_confirmation(ARTA, login.user, language_of(request))
        return go_to("/?sent=true")
    except HTTPException as error:
        problem, status = problem_of(error)
        return await apps_page(request, login.user, status, problem)


@router.post("/language")
async def choose_language(language: Text = "", page: Text = "/") -> Response:
    known = {route.path for route in router.routes if "GET" in route.methods}
    response = go_to(page if page in known else "/")
    if language in WORDS:
        response.set_cookie(
            LANGUAGE_COOKIE,
            language,
            max_age=YEAR,
            secure=COOKIE.startswith("__Host-"),
            httponly=True,
            samesite="lax",
        )
    return response
