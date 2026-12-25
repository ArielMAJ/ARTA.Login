"""What every page has: its language, its words and its headers."""

import json
from pathlib import Path
from typing import Any

from fastapi import Request, Response
from fastapi.templating import Jinja2Templates

from src.configs.envs import Config

FOLDER = Path(__file__).parent
WORDS: dict[str, dict[str, Any]] = {
    file.stem: json.loads(file.read_text(encoding="utf-8"))
    for file in sorted((FOLDER / "languages").glob("*.json"))
}
DEFAULT = "en"
LANGUAGE_COOKIE = "arta_language"

IS_SECURE = Config.SITE_URL.startswith("https://")


def cookie_name(name: str) -> str:
    """With the prefix, browsers refuse one that another subdomain tries to put here."""
    return f"__Host-{name}" if IS_SECURE else name


templates = Jinja2Templates(directory=FOLDER / "templates")

HEADERS = {
    "Content-Security-Policy": "; ".join(
        (
            "default-src 'none'",
            "script-src 'self'",
            "style-src 'self'",
            "img-src 'self'",
            "form-action 'self'",
            "base-uri 'none'",
            "frame-ancestors 'none'",
            "require-trusted-types-for 'script'",
        )
    ),
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    # The browser says where each form comes from, and other sites don't learn anything
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def language_of(request: Request) -> str:
    """The one that the person chose, and then the ones of the browser."""
    accepted = request.headers.get("accept-language", "")[:500].split(",")
    chosen = request.cookies.get(LANGUAGE_COOKIE, "")
    for tag in (chosen, *(part.split(";")[0].strip() for part in accepted)):
        for language in WORDS:
            if tag and language.split("-")[0].lower() == tag.split("-")[0].lower():
                return language
    return DEFAULT


def render(
    request: Request, page: str, status: int = 200, error: str = "", **values: Any
) -> Response:
    language = language_of(request)
    words = WORDS[language]
    flow = values.get("flow")
    headers = {}
    if flow:
        # Browsers also apply this to where a form ends up, which is the app
        headers["Content-Security-Policy"] = HEADERS["Content-Security-Policy"].replace(
            "form-action 'self'", f"form-action 'self' {flow.answers_to}"
        )
    return templates.TemplateResponse(
        request,
        f"{page}.html",
        {
            "t": words,
            "a": words["panel"],
            "p": words["privacy_page"],
            "language": language,
            "languages": {tag: WORDS[tag]["language"] for tag in WORDS},
            "error": words["errors"].get(error),
            **values,
        },
        status_code=status,
        headers=headers,
    )
