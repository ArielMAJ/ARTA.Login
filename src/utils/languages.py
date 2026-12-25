import re
from typing import Annotated

from fastapi import Depends, Header

MAX_TAG = 35
TAG = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*")


def first_language(accepted: str | None) -> str | None:
    """
    The one that the person prefers, of an `Accept-Language` such as `pt-BR,pt;q=0.9`.
    Which languages the emails have is up to ARTA.Notifications.
    """
    tag = (accepted or "").split(",")[0].split(";")[0].strip()
    return tag if len(tag) <= MAX_TAG and TAG.fullmatch(tag) else None


def language_dependency(
    accepted: Annotated[
        str | None,
        Header(
            alias="Accept-Language",
            description="Language that the person is using now",
        ),
    ] = None,
) -> str | None:
    return first_language(accepted)


CurrentLanguage = Annotated[str | None, Depends(language_dependency)]
"""None when the project doesn't say it"""
