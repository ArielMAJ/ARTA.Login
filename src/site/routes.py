import re
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi_async_sqlalchemy import db
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from src.configs.envs import Config
from src.configs.projects import LoginMethod
from src.database.models.apps import App
from src.database.models.users import User
from src.exceptions.http_exceptions import (
    CredentialsException,
    EmailNotSentException,
    EmailsNotAvailableException,
    EmailTooSoonException,
    InvalidLinkException,
    UserAlreadyRegistereException,
)
from src.schemas.auth import EmailIn, LinkToken, NewPassword
from src.schemas.user import NameRules, PasswordRules, UserRegister
from src.services.auth import AuthService
from src.services.email_link_service import EmailLinkService
from src.services.session_service import SessionService
from src.services.signup_service import SignupService
from src.services.user_service import UserService
from src.site.openid import flow_for
from src.site.pages import IS_SECURE, LANGUAGE_COOKIE, WORDS, language_of, render
from src.site.session import ARTA, COOKIE, login_of, wait_of
from src.utils.auth_util import verify_password_of
from src.utils.rate_limits import (
    CONFIRMATION,
    LOGIN,
    PASSWORD,
    RESET,
    SITE_ACCOUNTS,
    SITE_TRIES,
    address_of,
    ask_email,
)
from src.utils.visitors import visitor_of_site

router = APIRouter()

YEAR = 365 * 24 * 60 * 60

Text = Annotated[str, Form(max_length=300)]


def go_to(path: str, flow_id: str = "") -> Response:
    """The flow is the login of an app that the person is in the middle of."""
    if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", flow_id):
        path = f"{'/continue' if path == '/' else path}?flow={flow_id}"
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
        case EmailTooSoonException():
            return "too_soon", 429
        case HTTPException(status_code=429):
            return "too_many", 429
        case EmailNotSentException() | EmailsNotAvailableException():
            return "email", 503
        case HTTPException():
            return "unavailable", 503
    raise error


PROBLEMS = (ValidationError, HTTPException)


async def unconfirmed_page(
    request: Request, user: User, status: int = 200, problem: str = "", **values: Any
) -> Response:
    unsent = problem == "email"
    wait = await wait_of(user)
    return render(
        request,
        "unconfirmed",
        status,
        problem,
        user=user,
        wait=wait,
        unsent=unsent,
        **values,
    )


async def apps_page(
    request: Request, user: User, status: int = 200, problem: str = "", **values: Any
) -> Response:
    apps = [
        app
        for app in await App.get_all(App.is_active)
        if LoginMethod.ARTA in app.login_methods
    ]
    apps.sort(key=lambda app: app.name.lower())
    is_admin = str(user.public_id) in Config.ADMIN_IDS
    for_admins = [app for app in apps if app.slug == Config.ADMIN_APP and is_admin]
    return render(
        request,
        "apps",
        status,
        problem,
        user=user,
        wait=await wait_of(user),
        unsent=problem == "email",
        apps=[app for app in apps if app.slug != Config.ADMIN_APP],
        for_admins=for_admins,
        **values,
    )


async def enter(email: str, password: str, flow_id: str) -> Response:
    username = email.strip().lower()
    if "\0" in username:
        raise CredentialsException()
    await LOGIN.consume(f"{ARTA.id} {username}")
    # The spaces around it are also left out when it is chosen
    user = await AuthService.authenticate_user(ARTA, username, password.strip())
    if not user:
        raise CredentialsException()
    return await let_in(user, go_to("/", flow_id))


async def let_in(user: User, response: Response) -> Response:
    token, _ = await AuthService.start_session(ARTA, user)
    response.set_cookie(
        COOKIE,
        token,
        max_age=ARTA.max_minutes * 60,
        path="/",
        secure=IS_SECURE,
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
async def show_login(
    request: Request, changed: bool = False, flow: str = ""
) -> Response:
    if await login_of(request):
        return go_to("/", flow)
    values = await flow_for(request, flow)
    return render(request, "login", changed=changed, **values)


@router.post("/login")
async def log_in(
    request: Request, email: Text = "", password: Text = "", flow: Text = ""
) -> Response:
    try:
        await SITE_TRIES.consume(address_of(request))
        return await enter(email, password, flow)
    except PROBLEMS as error:
        problem, status = problem_of(error)
        values = await flow_for(request, flow)
        return render(request, "login", status, problem, email=email, **values)


@router.get("/signup")
async def show_signup(request: Request, flow: str = "") -> Response:
    if await login_of(request):
        return go_to("/", flow)
    return render(request, "signup", **await flow_for(request, flow))


@router.post("/signup")
async def sign_up(
    request: Request,
    name: Text = "",
    email: Text = "",
    password: Text = "",
    flow: Text = "",
) -> Response:
    values = {"name": name, "email": email, **await flow_for(request, flow)}
    try:
        await SITE_TRIES.consume(address_of(request))
        account = UserRegister(name=name, email=email, password=password)
        await SITE_ACCOUNTS.consume(address_of(request))
        created = await UserService(ARTA).create_default_user(
            account, language_of(request), values.get("flow_id", "")
        )
        await SignupService.tell(ARTA, created, visitor_of_site(request))
        entered = await enter(account.email, account.password, flow)
        if created.is_email_sent is not False:
            return entered
        # Going on would say that the link is in the email
        if values.get("flow_id"):
            page = await unconfirmed_page(request, created, 200, "email", **values)
        else:
            page = await apps_page(request, created, 200, "email")
        page.headers.append("set-cookie", entered.headers["set-cookie"])
        return page
    except IntegrityError:
        # Someone created the same one at the same time
        await db.session.rollback()
        return render(request, "signup", 400, "taken", **values)
    except PROBLEMS as error:
        problem, status = problem_of(error)
        return render(request, "signup", status, problem, **values)


@router.post("/logout")
async def log_out(request: Request, flow: Text = "") -> Response:
    login = await login_of(request)
    if login:
        await SessionService.end(ARTA, login.user.id, login.id)
    response = go_to("/login", flow)
    response.delete_cookie(COOKIE, path="/", secure=IS_SECURE)
    return response


@router.get("/account")
async def show_account(request: Request, done: str = "") -> Response:
    login = await login_of(request)
    if not login:
        return go_to("/login")
    return render(request, "account", user=login.user, name=login.user.name, done=done)


@router.post("/account")
async def change_account(
    request: Request,
    what: Text = "",
    name: Text = "",
    current: Text = "",
    password: Text = "",
) -> Response:
    """The name, or the password. Each form of the page sends only its own."""
    login = await login_of(request)
    if not login:
        return go_to("/login")
    user = login.user
    try:
        if what == "name":
            await user.update(name=NameRules(name=name).name)
            return RedirectResponse("/account?done=name", 303)
        new = PasswordRules(password=password)
        await PASSWORD.consume(str(user.id))
        if not await verify_password_of(current.strip(), user.password):
            problem, status = "password_wrong", 401
        else:
            await UserService(ARTA).change_password(
                user, new.password, language_of(request)
            )
            await SessionService.end(ARTA, user.id, login.id)
            # Every other device has to log in again
            return await let_in(
                user,
                RedirectResponse("/account?done=password#change-password", 303),
            )
    except PROBLEMS as error:
        problem, status = problem_of(error)
    return render(
        request,
        "account",
        status,
        problem,
        user=user,
        name=name if what == "name" else user.name,
        failed="name" if what == "name" else "password",
    )


@router.get("/privacy")
async def show_privacy(request: Request) -> Response:
    return render(request, "privacy", contact=Config.SITE_CONTACT)


@router.get("/delete-account")
async def show_delete(request: Request) -> Response:
    """Its own address, as the stores of phone apps ask for a link to it."""
    login = await login_of(request)
    return render(request, "delete", user=login.user if login else None)


@router.post("/delete-account")
async def delete_account(request: Request, password: Text = "") -> Response:
    login = await login_of(request)
    if not login:
        return go_to("/login")
    try:
        await PASSWORD.consume(str(login.user.id))
        if not await verify_password_of(password.strip(), login.user.password):
            return render(request, "delete", 401, "password_wrong", user=login.user)
        await SessionService.end(ARTA, login.user.id, login.id)
        await UserService(ARTA).delete_user(login.user.id)
    except HTTPException as error:
        problem, status = problem_of(error)
        return render(request, "delete", status, problem, user=login.user)
    response = render(request, "delete", done=True)
    response.delete_cookie(COOKIE, path="/", secure=IS_SECURE)
    return response


@router.get("/forgot-password")
async def show_forgot(request: Request, flow: str = "") -> Response:
    return render(request, "forgot", **await flow_for(request, flow))


@router.post("/forgot-password")
async def forgot(request: Request, email: Text = "", flow: Text = "") -> Response:
    values = await flow_for(request, flow)
    try:
        await SITE_TRIES.consume(address_of(request))
        address = EmailIn(email=email).email
        await ask_email(RESET, f"{ARTA.id} {address}")
        await EmailLinkService.request_reset(
            ARTA, address, language_of(request), values.get("flow_id", "")
        )
        return render(request, "forgot", sent=True, **values)
    except PROBLEMS as error:
        problem, status = problem_of(error)
        return render(request, "forgot", status, problem, email=email, **values)


@router.get("/reset-password")
async def show_reset(request: Request) -> Response:
    return render(request, "reset")


@router.post("/reset-password")
async def reset(
    request: Request, token: Text = "", password: Text = "", flow: Text = ""
) -> Response:
    try:
        await SITE_TRIES.consume(address_of(request))
        new = NewPassword(token=token, password=password)
        await EmailLinkService.reset(
            ARTA, new.token, new.password, language_of(request)
        )
        # With the login of an app in the middle, this is only one step of it
        return go_to("/login", flow) if flow else go_to("/login?changed=true")
    except PROBLEMS as error:
        problem, status = problem_of(error)
        return render(request, "reset", status, problem, token=token, flow_id=flow)


@router.get("/confirm-email")
async def show_confirm(request: Request) -> Response:
    """Only the button of the page confirms it, as mail scanners open the links."""
    return render(request, "confirm")


@router.post("/confirm-email")
async def confirm(request: Request, token: Text = "", flow: Text = "") -> Response:
    values = await flow_for(request, flow)
    try:
        await SITE_TRIES.consume(address_of(request))
        await EmailLinkService.confirm(ARTA, LinkToken(token=token).token)
        return render(request, "confirm", done=True, **values)
    except ValidationError:
        return render(request, "confirm", 400, "link", failed=True, **values)
    except HTTPException as error:
        problem, status = problem_of(error)
        return render(request, "confirm", status, problem, failed=True, **values)


@router.post("/send-confirmation")
async def send_confirmation(request: Request, flow: Text = "") -> Response:
    login = await login_of(request)
    if not login:
        return go_to("/login", flow)
    values = await flow_for(request, flow)
    try:
        await ask_email(CONFIRMATION, str(login.user.id))
        await EmailLinkService.send_confirmation(
            ARTA, login.user, language_of(request), values.get("flow_id", "")
        )
        if values:
            return await unconfirmed_page(request, login.user, sent=True, **values)
        return go_to("/?sent=true")
    except HTTPException as error:
        problem, status = problem_of(error)
        if values:
            return await unconfirmed_page(
                request, login.user, status, problem, **values
            )
        return await apps_page(request, login.user, status, problem)


@router.post("/language")
async def choose_language(
    language: Text = "", page: Text = "/", flow: Text = ""
) -> Response:
    # From here, and never what was written, which could be the address of another site
    pages = [route.path for route in router.routes if "GET" in route.methods]
    known = next((path for path in pages if path == page), None)
    response = go_to(known or "/", flow)
    chosen = next((tag for tag in WORDS if tag == language), None)
    if chosen:
        response.set_cookie(
            LANGUAGE_COOKIE,
            chosen,
            max_age=YEAR,
            secure=IS_SECURE,
            httponly=True,
            samesite="lax",
        )
    return response
