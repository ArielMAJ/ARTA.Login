"""
Google and Apple, which say who a person is by OpenID Connect, and GitHub, which has to be
asked. They only know this service, so one address there and one set of keys serve every app.
"""

import hmac
import json
import re
import time
from base64 import urlsafe_b64encode
from dataclasses import dataclass
from hashlib import sha256
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from loguru import logger

from src.configs.envs import Config
from src.configs.projects import LoginMethod

TIMEOUT_SECONDS = 10
KEYS_SECONDS = 60 * 60
NEW_KEYS_SECONDS = 60
"""How often an unknown key can make this service ask for the keys again"""
APPLE_SECRET_SECONDS = 5 * 60
HIDDEN = "@privaterelay.appleid.com"


@dataclass(frozen=True)
class Provider:
    method: LoginMethod
    authorize_url: str
    token_url: str
    scope: str
    asks: tuple[tuple[str, str], ...]
    has_pkce: bool
    keys_url: str = ""
    """Of what it signs. GitHub signs nothing"""
    issuers: tuple[str, ...] = ()


GOOGLE = Provider(
    method=LoginMethod.GOOGLE,
    authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
    token_url="https://oauth2.googleapis.com/token",
    keys_url="https://www.googleapis.com/oauth2/v3/certs",
    issuers=("https://accounts.google.com", "accounts.google.com"),
    scope="openid email profile",
    asks=(("prompt", "select_account"),),
    has_pkce=True,
)
APPLE = Provider(
    method=LoginMethod.APPLE,
    authorize_url="https://appleid.apple.com/auth/authorize",
    token_url="https://appleid.apple.com/auth/token",
    keys_url="https://appleid.apple.com/auth/keys",
    issuers=("https://appleid.apple.com",),
    scope="name email",
    # It refuses to give the name or the email in the address, only in a form
    asks=(("response_mode", "form_post"),),
    has_pkce=False,
)
GITHUB = Provider(
    method=LoginMethod.GITHUB,
    authorize_url="https://github.com/login/oauth/authorize",
    token_url="https://github.com/login/oauth/access_token",
    # Only reads the emails. What is public needs no permission
    scope="user:email",
    asks=(("prompt", "select_account"),),
    has_pkce=True,
)
GITHUB_USER = "https://api.github.com/user"
GITHUB_EMAILS = "https://api.github.com/user/emails"
PROVIDERS = {provider.method.value: provider for provider in (GOOGLE, APPLE, GITHUB)}


@dataclass(frozen=True)
class Someone:
    """Who logged in somewhere else."""

    provider: str
    subject: str
    """What never changes there"""
    email: str
    is_email_confirmed: bool
    """If it is surely theirs now, and not only on the day that they signed up there"""
    name: str
    language: str | None = None


class ProviderFailed(Exception):
    """What went wrong there. Never with what they answered, which has the tokens."""


def configured() -> set[str]:
    """The ones that have all of their keys, in the site."""
    settings = Config.PROVIDERS
    found = set()
    if settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET:
        found.add(LoginMethod.GOOGLE.value)
    if (
        settings.APPLE_CLIENT_ID
        and settings.APPLE_TEAM_ID
        and settings.APPLE_KEY_ID
        and settings.APPLE_PRIVATE_KEY
    ):
        found.add(LoginMethod.APPLE.value)
    if settings.GITHUB_CLIENT_ID and settings.GITHUB_CLIENT_SECRET:
        found.add(LoginMethod.GITHUB.value)
    return found


def announced() -> set[str]:
    """
    The ones that the API can offer. It only has their ids, which are public: the rest of
    the keys are in the site, which is where people go.
    """
    return {name for name, provider in PROVIDERS.items() if _client_id(provider)}


def callback_of(provider: Provider) -> str:
    """Has to be registered there, exactly like this."""
    return f"{Config.SITE_URL}/external/{provider.method.value}/callback"


def _client_id(provider: Provider) -> str:
    settings = Config.PROVIDERS
    return {
        LoginMethod.GOOGLE: settings.GOOGLE_CLIENT_ID,
        LoginMethod.APPLE: settings.APPLE_CLIENT_ID,
        LoginMethod.GITHUB: settings.GITHUB_CLIENT_ID,
    }[provider.method]


def _secret(provider: Provider) -> str:
    settings = Config.PROVIDERS
    if provider is GOOGLE:
        return settings.GOOGLE_CLIENT_SECRET
    if provider is GITHUB:
        return settings.GITHUB_CLIENT_SECRET
    # Apple has none. Each request takes one signed with the key, so nothing expires
    now = int(time.time())
    return jwt.encode(
        {
            "iss": settings.APPLE_TEAM_ID,
            "iat": now,
            "exp": now + APPLE_SECRET_SECONDS,
            "aud": APPLE.issuers[0],
            "sub": settings.APPLE_CLIENT_ID,
        },
        settings.APPLE_PRIVATE_KEY,
        algorithm="ES256",
        headers={"kid": settings.APPLE_KEY_ID},
    )


def challenge_of(verifier: str) -> str:
    digest = sha256(verifier.encode()).digest()
    return urlsafe_b64encode(digest).rstrip(b"=").decode()


def address_to(provider: Provider, state: str, nonce: str, verifier: str) -> str:
    """Where the person goes to log in."""
    query = {
        "client_id": _client_id(provider),
        "redirect_uri": callback_of(provider),
        "response_type": "code",
        "scope": provider.scope,
        "state": state,
        **dict(provider.asks),
    }
    if provider.keys_url:
        query["nonce"] = nonce
    if provider.has_pkce:
        query["code_challenge"] = challenge_of(verifier)
        query["code_challenge_method"] = "S256"
    return f"{provider.authorize_url}?{urlencode(query)}"


async def person_of(
    provider: Provider, code: str, nonce: str, verifier: str, given_name: str = ""
) -> Someone:
    """
    Asks who the person is. The answer of Google and of Apple only counts with their
    signature, and GitHub gives a token that is used here once and never kept.
    """
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": callback_of(provider),
        "client_id": _client_id(provider),
        **({"code_verifier": verifier} if provider.has_pkce else {}),
    }
    try:
        form["client_secret"] = _secret(provider)
    except (ValueError, TypeError, jwt.PyJWTError):
        raise ProviderFailed("the key in the settings is wrong") from None
    answer = await _ask(provider.token_url, form)
    if provider is GITHUB:
        return await _someone_of_github(answer.get("access_token"))
    token = answer.get("id_token")
    if not isinstance(token, str):
        raise ProviderFailed("no id_token")
    claims = await _read(provider, token)
    if not hmac.compare_digest(str(claims.get("nonce", "")).encode(), nonce.encode()):
        raise ProviderFailed("another nonce")
    return _someone(provider, claims, given_name)


def _someone(provider: Provider, claims: dict[str, Any], given_name: str) -> Someone:
    email = str(claims.get("email") or "").strip().lower()
    # Apple has written it as a text
    is_confirmed = claims.get("email_verified") in (True, "true")
    if provider is GOOGLE:
        # The addresses that aren't of Google were only confirmed once, long ago maybe,
        # and can be of someone else by now
        is_confirmed = is_confirmed and (
            email.endswith("@gmail.com") or bool(claims.get("hd"))
        )
    return Someone(
        provider=provider.method.value,
        subject=str(claims["sub"]),
        email=email if len(email) <= 255 and "\0" not in email else "",
        is_email_confirmed=is_confirmed,
        name=_name(str(claims.get("name") or given_name), email),
    )


async def _someone_of_github(token: Any) -> Someone:
    if not isinstance(token, str) or not token.isascii() or not token.isprintable():
        raise ProviderFailed("no access_token")
    person = await _ask(GITHUB_USER, token=token)
    # The number of the account. Its user name can change, and then be of someone else
    subject = person.get("id")
    if type(subject) is not int or subject <= 0:
        raise ProviderFailed("nobody")
    email = ""
    for one in await _ask(GITHUB_EMAILS, token=token, kind=list):
        # The others can't be of the person, or be old
        if isinstance(one, dict) and one.get("primary") and one.get("verified") is True:
            email = str(one.get("email") or "").strip().lower()
    return Someone(
        provider=LoginMethod.GITHUB.value,
        subject=str(subject),
        email=email if len(email) <= 255 and "\0" not in email else "",
        # It was only confirmed once, long ago maybe, and can be of someone else by now
        is_email_confirmed=False,
        name=_name(str(person.get("name") or person.get("login") or ""), email),
    )


def _name(written: str, email: str) -> str:
    """
    Only letters, as in the sign up, since it goes in the emails. Apple only says it the
    first time, and lets people write any.
    """
    before = "" if email.endswith(HIDDEN) else email.partition("@")[0]
    for text in (written, before):
        letters = "".join(c if c.isalpha() or c in "'’-" else " " for c in text)
        name = " ".join(letters.split())[:100].strip()
        if any(char.isalpha() for char in name):
            return name
    return "ARTA"


def name_in(user: str) -> str:
    """Of the form of Apple: `{"name": {"firstName": "...", "lastName": "..."}}`"""
    try:
        name = json.loads(user)["name"]
        parts = (name.get("firstName"), name.get("lastName"))
        return " ".join(part for part in parts if isinstance(part, str))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return ""


async def _ask(
    url: str,
    form: dict[str, str] | None = None,
    token: str = "",
    kind: type[dict] | type[list] = dict,
) -> Any:
    headers = {"Accept": "application/json"}  # GitHub writes a form without it
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with httpx.AsyncClient(
            # Tries again only when it couldn't connect
            transport=httpx.AsyncHTTPTransport(retries=2),
            timeout=TIMEOUT_SECONDS,
            headers=headers,
        ) as client:
            response = await (client.post(url, data=form) if form else client.get(url))
        answer = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise ProviderFailed(type(error).__name__) from None
    error = answer.get("error") if isinstance(answer, dict) else None
    # GitHub says what is wrong with a 200
    if response.status_code != 200 or error or not isinstance(answer, kind):
        # A name of the standard, such as `invalid_client`, says which setting is wrong
        known = isinstance(error, str) and re.fullmatch(r"[a-z_]{1,40}", error)
        raise ProviderFailed(f"{response.status_code} {error if known else ''}")
    return answer


_keys: dict[str, tuple[float, dict[str, jwt.PyJWK]]] = {}


async def _key(provider: Provider, kid: str) -> jwt.PyJWK:
    asked_at, keys = _keys.get(provider.keys_url, (0.0, {}))
    age = time.monotonic() - asked_at if keys else float("inf")
    if age > KEYS_SECONDS or (kid not in keys and age > NEW_KEYS_SECONDS):
        try:
            found = jwt.PyJWKSet.from_dict(await _ask(provider.keys_url))
        except jwt.PyJWTError:
            raise ProviderFailed("its keys can't be read") from None
        keys = {key.key_id: key for key in found.keys if key.key_id}
        _keys[provider.keys_url] = (time.monotonic(), keys)
    if kid not in keys:
        raise ProviderFailed("an unknown key")
    return keys[kid]


async def _read(provider: Provider, token: str) -> dict[str, Any]:
    try:
        kid = str(jwt.get_unverified_header(token).get("kid"))
        key = await _key(provider, kid)
        return jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=_client_id(provider),
            issuer=provider.issuers,
            leeway=60,
            options={"require": ["iss", "aud", "exp", "iat", "sub"]},
        )
    except (jwt.PyJWTError, TypeError) as error:
        raise ProviderFailed(type(error).__name__) from None


def log_failure(provider: Provider, error: ProviderFailed) -> None:
    logger.error(f"Login with {provider.method.value} failed: {error}")
