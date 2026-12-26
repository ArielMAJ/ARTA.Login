"""Where the apps send the person, and where they ask who it is."""

import base64
import re
import time
from typing import Annotated
from urllib.parse import unquote_plus

from fastapi import APIRouter, Form, Header, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from src.configs.envs import Config
from src.services.auth import Login
from src.services.openid_service import SCOPES, Flow, OpenIdService, Refused
from src.services.signing_service import ALGORITHM, SigningService
from src.site.pages import IS_SECURE, cookie_name, render
from src.site.session import login_of, wait_of
from src.utils.rate_limits import OPENID, WRONG_KEYS, address_of

router = APIRouter()

FLOW_COOKIE = "arta_flow"
"""Which browser began it. Only that one goes back to the middle of the login of the app"""
LONGEST = 1000
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
PROMPTS = {"none", "login", "consent", "select_account"}

Text = Annotated[str, Form(max_length=2000)]


@router.get("/.well-known/openid-configuration")
async def discovery() -> JSONResponse:
    site = Config.SITE_URL
    return JSONResponse(
        {
            "issuer": site,
            "authorization_endpoint": f"{site}/oauth/authorize",
            "token_endpoint": f"{site}/oauth/token",
            "userinfo_endpoint": f"{site}/oauth/userinfo",
            "jwks_uri": f"{site}/oauth/keys",
            "scopes_supported": SCOPES,
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": [ALGORITHM],
            "token_endpoint_auth_methods_supported": [
                "client_secret_basic",
                "client_secret_post",
                "none",
            ],
            "code_challenge_methods_supported": ["S256"],
            "prompt_values_supported": sorted(PROMPTS),
            "claims_supported": [
                *("sub", "name", "locale", "email", "email_verified"),
                *("iss", "aud", "exp", "iat", "auth_time", "nonce"),
            ],
            "authorization_response_iss_parameter_supported": True,
            "request_parameter_supported": False,
            "request_uri_parameter_supported": False,
            "ui_locales_supported": ["en", "pt-BR", "es"],
        }
    )


@router.get("/oauth/keys")
async def keys() -> JSONResponse:
    return JSONResponse({"keys": await SigningService.public_keys()})


@router.get("/oauth/authorize")
async def authorize(request: Request) -> Response:
    given = request.query_params
    app = await OpenIdService.app_of(given.get("client_id", "")[:LONGEST])
    redirect_uri = given.get("redirect_uri", "")
    # Until both are right nobody goes anywhere, or this would send people to any site
    if (
        not app
        or redirect_uri not in app.redirect_uris
        or len(given.getlist("client_id")) != 1
        or len(given.getlist("redirect_uri")) != 1
    ):
        return render(request, "message", 400, "app")
    state = given.get("state")
    flow = Flow(
        app_id=app.id,
        app_name=app.name,
        app_url=app.app_url,
        login_url=app.login_url,
        redirect_uri=redirect_uri,
        challenge=given.get("code_challenge", ""),
        scopes=[s for s in SCOPES if s in given.get("scope", "").split()],
        state=state if state is None or len(state) <= LONGEST else None,
        nonce=given.get("nonce"),
        prompt=given.get("prompt", "").split(),
        created_at=int(time.time()),
    )
    error = _problem_of(request, flow)
    if error:
        return RedirectResponse(flow.answer(error=error), 303)
    if "max_age" in given:
        flow.max_age = int(given["max_age"])
    flow_id = await OpenIdService.start(flow)
    response = await advance(request, flow_id, is_new=True)
    response.set_cookie(
        cookie_name(FLOW_COOKIE),
        flow_id,
        max_age=60 * 60,
        path="/",
        secure=IS_SECURE,
        httponly=True,
        samesite="lax",
    )
    return response


def _problem_of(request: Request, flow: Flow) -> str | None:
    given = request.query_params
    names = [name for name, _ in given.multi_items()]
    if len(set(names)) != len(names) or any(len(v) > LONGEST for v in given.values()):
        return "invalid_request"
    if "request" in given or "request_uri" in given:
        return "request_not_supported"
    if given.get("response_type") != "code":
        return "unsupported_response_type"
    if "openid" not in flow.scopes:
        return "invalid_scope"
    is_wrong = (
        given.get("response_mode", "query") != "query"
        or given.get("code_challenge_method") != "S256"
        or not CHALLENGE.fullmatch(flow.challenge)
        or not PROMPTS.issuperset(flow.prompt)
        or ("none" in flow.prompt and len(flow.prompt) > 1)
        or not re.fullmatch(r"\d{1,9}", given.get("max_age", "0"), re.ASCII)
    )
    return "invalid_request" if is_wrong else None


async def flow_for(request: Request, flow_id: str) -> dict:
    """For the pages in the middle of the login of an app, to say which and go back."""
    flow = await OpenIdService.flow_of(flow_id) if flow_id else None
    return {"flow": flow, "flow_id": flow_id} if flow else {}


async def advance(
    request: Request, flow_id: str, *, is_new: bool = False, agreed: bool = False
) -> Response:
    """The next step of the person, or back to the app when there is none left."""
    flow = await OpenIdService.flow_of(flow_id)
    if not flow:
        return render(request, "message", 400, "flow")
    is_same_browser = request.cookies.get(cookie_name(FLOW_COOKIE)) == flow_id
    if not is_new and not (is_same_browser and flow.is_recent):
        # Another device, from the link of an email. The app begins the login again
        return RedirectResponse(flow.login_url or flow.app_url, 303)
    login = await login_of(request)
    step, error = await _step_of(flow, login, agreed)
    if step in ("", "consent"):
        why = await OpenIdService.why_not(login.user, flow)
        if why and "none" in flow.prompt:
            return await _refuse(flow_id, flow, "access_denied")
        if why:
            return render(request, "message", 403, why)
    if step:
        if "none" in flow.prompt:
            return await _refuse(flow_id, flow, error)
        user = login.user if login else None
        wait = await wait_of(user) if step == "unconfirmed" else 0
        return render(request, step, user=user, flow=flow, flow_id=flow_id, wait=wait)
    if agreed:
        await OpenIdService.remember_consent(login.user, flow)
    try:
        there = await OpenIdService.finish(flow_id, flow, login.user, login.started_at)
    except Refused:
        return render(request, "message", 400, "flow")
    return RedirectResponse(there, 303)


async def _step_of(flow: Flow, login: Login | None, agreed: bool) -> tuple[str, str]:
    """Which page is missing, and what an app hears when it asked to show none."""
    if not login or login.started_at < flow.needs_login_after():
        return "login", "login_required"
    if not login.user.is_email_confirmed:
        return "unconfirmed", "interaction_required"
    asks_again = {"consent", "select_account"} & set(flow.prompt)
    if agreed or (not asks_again and await OpenIdService.has_consent(login.user, flow)):
        return "", ""
    return "consent", "consent_required"


async def _refuse(flow_id: str, flow: Flow, error: str) -> Response:
    return RedirectResponse(await OpenIdService.refuse(flow_id, flow, error), 303)


@router.get("/continue")
async def go_on(request: Request, flow: str = "") -> Response:
    return await advance(request, flow)


@router.post("/continue")
async def decide(request: Request, flow: Text = "", answer: Text = "") -> Response:
    if answer == "yes":
        return await advance(request, flow, agreed=True)
    found = await OpenIdService.flow_of(flow)
    if not found:
        return render(request, "message", 400, "flow")
    return await _refuse(flow, found, "access_denied")


@router.post("/oauth/token")
async def token(
    request: Request,
    grant_type: Text = "",
    code: Text = "",
    redirect_uri: Text = "",
    code_verifier: Text = "",
    client_id: Text = "",
    client_secret: Annotated[str | None, Form(max_length=2000)] = None,
    authorization: str = Header(""),
) -> JSONResponse:
    try:
        if authorization:
            if client_secret is not None:
                raise Refused("invalid_request")
            client_id, client_secret = _basic(authorization)
        try:
            app = await OpenIdService.authenticate_app(client_id, client_secret)
        except Refused:
            await WRONG_KEYS.consume(address_of(request))
            raise
        await OPENID.consume(app.slug)
        if grant_type != "authorization_code":
            raise Refused("unsupported_grant_type")
        if not code or not VERIFIER.fullmatch(code_verifier):
            raise Refused("invalid_request")
        return JSONResponse(
            await OpenIdService.exchange(
                app, client_secret is not None, code, redirect_uri, code_verifier
            )
        )
    except Refused as refused:
        headers = {"WWW-Authenticate": "Basic"} if refused.status == 401 else None
        return JSONResponse({"error": refused.error}, refused.status, headers)


def _basic(authorization: str) -> tuple[str, str]:
    kind, _, value = authorization.partition(" ")
    try:
        if kind.lower() != "basic":
            raise ValueError
        text = base64.b64decode(value, validate=True).decode()
        name, colon, secret = text.partition(":")
        if not colon:
            raise ValueError
    except ValueError:
        raise Refused("invalid_client", 401) from None
    return unquote_plus(name), unquote_plus(secret)


@router.get("/oauth/userinfo")
async def userinfo(request: Request, authorization: str = Header("")) -> JSONResponse:
    kind, _, given = authorization.partition(" ")
    try:
        if kind.lower() != "bearer" or not given:
            raise Refused("invalid_token", 401)
        return JSONResponse(await OpenIdService.person_of(given))
    except Refused:
        await WRONG_KEYS.consume(address_of(request))
        headers = {"WWW-Authenticate": 'Bearer error="invalid_token"'}
        return JSONResponse({"error": "invalid_token"}, 401, headers)
