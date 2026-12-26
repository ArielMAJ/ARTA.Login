"""
Who is on the other side, for the email that tells about a new account. The server of an
app says it, as here only that server is seen.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import unquote

from fastapi import Depends, Request

from src.utils.rate_limits import address_of

LONGEST = 200
SYSTEMS = (
    # An Android also says Linux, and an iPhone also says Mac
    ("Android", "Android"),
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Windows", "Windows"),
    ("Mac OS X", "macOS"),
    ("CrOS", "ChromeOS"),
    ("Linux", "Linux"),
)
BROWSERS = (
    # Almost all of them also say Chrome or Safari
    ("Edg", "Edge"),
    ("OPR/", "Opera"),
    ("SamsungBrowser", "Samsung Internet"),
    ("Firefox/", "Firefox"),
    ("FxiOS", "Firefox"),
    ("CriOS", "Chrome"),
    ("Chrome/", "Chrome"),
    ("Safari/", "Safari"),
)


@dataclass(frozen=True)
class Visitor:
    ip: str | None = None
    location: str | None = None
    device: str | None = None


def device_of(agent: str) -> str | None:
    """`Chrome, Android`, or what it says when it isn't a known one."""
    known = [
        next((name for mark, name in names if mark in agent), None)
        for names in (BROWSERS, SYSTEMS)
    ]
    return ", ".join(filter(None, known)) or agent[:LONGEST] or None


def _read(headers: Mapping[str, str], name: str) -> str | None:
    """They come as in an address, since a header can't have every letter."""
    return unquote(headers.get(name, ""))[:LONGEST].strip() or None


def visitor_from_app(request: Request) -> Visitor:
    """What the server of the app says. Nothing when it doesn't say it."""
    return Visitor(
        ip=_read(request.headers, "x-person-ip"),
        location=_read(request.headers, "x-person-location"),
        device=device_of(_read(request.headers, "x-person-device") or ""),
    )


def visitor_of_site(request: Request) -> Visitor:
    """Of the pages of here, which people open themselves. Vercel says the place."""
    places = ("city", "country-region", "country")
    found = [_read(request.headers, f"x-vercel-ip-{place}") for place in places]
    return Visitor(
        ip=address_of(request),
        location=", ".join(filter(None, found)) or None,
        device=device_of(request.headers.get("user-agent", "")[:500]),
    )


CurrentVisitor = Annotated[Visitor, Depends(visitor_from_app)]
