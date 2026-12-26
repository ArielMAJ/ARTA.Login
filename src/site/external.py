"""
Where an app sends a person who chose Google, Apple or GitHub. They go on to there without seeing
any page of this site, and come back to the app with a code that works once.
"""

import re
from typing import Annotated

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from src.database.models.apps import App
from src.services import provider_service as providers
from src.services.external_service import ExternalFlow, begin, take, write_code
from src.services.provider_service import PROVIDERS, Provider, ProviderFailed
from src.site.pages import IS_SECURE, cookie_name, language_of, render
from src.utils.rate_limits import SITE_TRIES, address_of

router = APIRouter(prefix="/external")

COOKIE = cookie_name("arta_external")
"""Which browser began it. Nobody can finish in another one a login that they began"""
MINUTES = 10
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
APPLE_CALLBACK = "/external/apple/callback"
"""Apple sends a form from its own site. What proves that it is right is the cookie"""

Text = Annotated[str, Form(max_length=4000)]


def _provider(name: str) -> Provider:
    if name not in PROVIDERS:
        raise HTTPException(404)
    return PROVIDERS[name]


@router.get("/{name}")
async def start(request: Request, name: str) -> Response:
    provider = _provider(name)
    given = request.query_params
    app = await App.get(App.slug == given.get("client_id", "")[:40], App.is_active)
    redirect_uri = given.get("redirect_uri", "")
    # Until both are right nobody goes anywhere, or this would send people to any site
    if (
        not app
        or name not in app.login_methods
        or redirect_uri not in app.redirect_uris
        or len({key for key, _ in given.multi_items()}) != len(given.multi_items())
    ):
        return render(request, "message", 400, "app")
    try:
        flow = ExternalFlow(
            provider=name,
            app_id=app.id,
            redirect_uri=redirect_uri,
            challenge=given.get("code_challenge", ""),
            state=given.get("state", ""),
        )
    except ValidationError:
        return render(request, "message", 400, "app")
    if (
        not CHALLENGE.fullmatch(flow.challenge)
        or given.get("code_challenge_method") != "S256"
    ):
        return RedirectResponse(flow.answer(error="invalid_request"), 303)
    if name not in providers.configured():
        return RedirectResponse(flow.answer(error="temporarily_unavailable"), 303)
    await SITE_TRIES.consume(address_of(request))
    flow_id = await begin(flow, MINUTES * 60)
    there = providers.address_to(provider, flow_id, flow.nonce, flow.verifier)
    response = RedirectResponse(there, 303)
    response.set_cookie(
        COOKIE,
        flow_id,
        max_age=MINUTES * 60,
        path="/",
        secure=IS_SECURE,
        httponly=True,
        # Browsers only send it with the form of Apple like this
        samesite="none" if provider is providers.APPLE and IS_SECURE else "lax",
    )
    return response


@router.get("/google/callback")
async def back_from_google(
    request: Request, state: str = "", code: str = "", error: str = ""
) -> Response:
    return await _finish(request, providers.GOOGLE, state, code, error)


@router.get("/github/callback")
async def back_from_github(
    request: Request, state: str = "", code: str = "", error: str = ""
) -> Response:
    return await _finish(request, providers.GITHUB, state, code, error)


@router.post("/apple/callback")
async def back_from_apple(
    request: Request,
    state: Text = "",
    code: Text = "",
    error: Text = "",
    user: Text = "",
) -> Response:
    return await _finish(
        request, providers.APPLE, state, code, error, providers.name_in(user)
    )


async def _finish(
    request: Request,
    provider: Provider,
    state: str,
    code: str,
    error: str,
    name: str = "",
) -> Response:
    # Before taking it, or whoever saw the address would end the login of the person
    is_same_browser = bool(state) and request.cookies.get(COOKIE) == state
    flow = await take(state) if is_same_browser else None
    if not flow or flow.provider != provider.method.value:
        return render(request, "message", 400, "flow")
    if error or not code:
        # Closing the page of the provider also comes here
        gave_up = error in ("access_denied", "user_cancelled_authorize")
        there = flow.answer(error="access_denied" if gave_up else "server_error")
    else:
        try:
            someone = await providers.person_of(
                provider, code[:4000], flow.nonce, flow.verifier, name
            )
            there = flow.answer(
                code=await write_code(flow, someone, language_of(request))
            )
        except ProviderFailed as failed:
            providers.log_failure(provider, failed)
            there = flow.answer(error="server_error")
    response = RedirectResponse(there, 303)
    response.delete_cookie(COOKIE, path="/", secure=IS_SECURE)
    return response
