"""
The projects whose people log in here. They are only registered in the settings, so nobody
can register one from the internet. The accounts are the same in all of them.
"""

import hmac
import os
import re
import secrets
from enum import StrEnum
from hashlib import sha256

from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator

IDLE_MINUTES = int(os.getenv("SESSION_IDLE_MINUTES") or 30)
MAX_MINUTES = int(os.getenv("SESSION_MAX_MINUTES") or 8 * 60)


class LoginMethod(StrEnum):
    PASSWORD = "password"
    """Email and password, with an account of only that app"""
    ARTA = "arta"
    GOOGLE = "google"
    GITHUB = "github"
    APPLE = "apple"


class WhoRegisters(StrEnum):
    EVERYONE = "everyone"
    LIST = "list"
    """Only the emails in the list"""
    NOBODY = "nobody"


class WhoEnters(StrEnum):
    EVERYONE = "everyone"
    """Who has an account"""
    LIST = "list"


class Project(BaseModel, frozen=True, extra="forbid", hide_input_in_errors=True):
    id: str = Field(pattern=r"^[a-z0-9-]{1,40}$")
    keys_sha256: tuple[str, ...] = Field(repr=False, default=())
    """More than one while a key is being changed"""
    app_id: int | None = None
    """In the database, for the ones whose accounts are only theirs"""
    login_methods: tuple[LoginMethod, ...] = (LoginMethod.PASSWORD,)
    idle_minutes: int = Field(IDLE_MINUTES, gt=0)
    """A login ends after this long without use"""
    max_minutes: int = Field(MAX_MINUTES, gt=0)
    """And this long after it started, even if used"""
    one_login: bool = True
    """A new login ends the one that the account had in this project"""
    who_registers: WhoRegisters = WhoRegisters.EVERYONE
    who_enters: WhoEnters = WhoEnters.EVERYONE
    allowed_emails: frozenset[str] = Field(repr=False, default=frozenset())
    max_accounts: int | None = Field(None, ge=0)
    max_online: int | None = Field(None, ge=1)
    """People with a login that works, at the same time"""
    name: str = ""
    """As people see it"""
    app_url: str = ""
    """Site with the pages that the links of the emails open"""
    notifications_api_key: str = Field("", repr=False)
    """Of this project in ARTA.Notifications, for its name and color in the emails"""

    @field_validator("keys_sha256")
    @classmethod
    def are_hashes(cls, keys: tuple[str, ...]) -> tuple[str, ...]:
        if not all(re.fullmatch(r"[0-9a-f]{64}", key) for key in keys):
            raise ValueError("Each key is the SHA-256 of the real one")
        return keys

    @field_validator("app_url")
    @classmethod
    def without_slash(cls, url: str) -> str:
        return url.rstrip("/")


ONLY_ONE = Project(id="default")
"""Without PROJECTS, there is only this one, and it needs no key"""


def read_projects(text: str) -> tuple[Project, ...]:
    if not text.strip():
        return ()
    try:
        projects = TypeAdapter(tuple[Project, ...]).validate_json(text)
    except ValidationError as error:
        # Without the original, which has what was written
        wrong = {".".join(map(str, problem["loc"])) for problem in error.errors()}
        raise ValueError(f"PROJECTS is wrong: {', '.join(sorted(wrong))}") from None
    if len({project.id for project in projects}) != len(projects):
        raise ValueError("Two projects in PROJECTS have the same id")
    if any(project.app_id is not None for project in projects):
        raise ValueError("The apps with app_id are in the database, not in PROJECTS")
    keys = [key for project in projects for key in project.keys_sha256]
    if len(set(keys)) != len(keys) or not all(p.keys_sha256 for p in projects):
        raise ValueError("Each project in PROJECTS needs a key of its own")
    return projects


def hash_key(key: str) -> str:
    """Enough for keys that are long and random"""
    return sha256(key.encode()).hexdigest()


def find_project(projects: tuple[Project, ...], api_key: str) -> Project | None:
    if not projects:
        return ONLY_ONE
    given = hash_key(api_key)
    found = None
    # Looks at all of them, so the time doesn't say how close it was
    for project in projects:
        for key in project.keys_sha256:
            if hmac.compare_digest(key, given):
                found = project
    return found


if __name__ == "__main__":
    # `make project-key`
    new = f"login_{secrets.token_urlsafe(32)}"
    print(f"Key, only for the project:   {new}")
    print(f"For keys_sha256 in PROJECTS: {hash_key(new)}")
