"""What the backoffice asks and hears about the apps."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from src.configs.projects import WhoEnters, WhoRegisters

Text = Annotated[str, Field(max_length=300)]
By = Annotated[str, Field(max_length=60)]
"""`arta:` and the public id of the ARTA account that is changing something"""


class _Given(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ByIn(_Given):
    by: By


class ActiveIn(ByIn):
    is_active: bool


class ProjectIn(ByIn):
    id: Annotated[str, Field(max_length=60)]
    name: Text
    url: Text


class Access(_Given):
    """Who can have an account, who can log in, and how many"""

    who_registers: WhoRegisters = WhoRegisters.EVERYONE
    who_enters: WhoEnters = WhoEnters.EVERYONE
    emails: Annotated[
        list[Annotated[str, Field(max_length=300)]], Field(max_length=1000)
    ] = []
    max_accounts: int | None = None
    max_online: int | None = None


class ProjectChange(ByIn):
    name: Text
    url: Text
    methods: Annotated[list[Annotated[str, Field(max_length=20)]], Field(max_length=10)]
    redirects: Annotated[list[Text], Field(max_length=20)]
    login_url: Text = ""
    access: Access | None = None
    """Stays as it is when it is missing, as from an older backoffice"""


class AccountsIn(_Given):
    """Which accounts of the app: some ids, or a part of the email"""

    ids: Annotated[
        list[Annotated[int, Field(ge=1, le=2**31 - 1)]], Field(max_length=100)
    ] = []
    email: Annotated[str, Field(max_length=255, pattern=r"^[^\x00]*$")] = ""


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str


class KeyOut(BaseModel):
    id: int
    created_at: datetime


class NewKeyOut(KeyOut):
    key: str


class ProjectOut(BaseModel):
    id: str
    name: str
    url: str
    is_active: bool
    methods: list[str]
    ready: list[str]
    """The types of login that work, for now"""
    redirects: list[str]
    login_url: str
    access: Access
    accounts: int
    online: int
    """People with a login that works now"""
    keys: list[KeyOut]


class ChangeOut(BaseModel):
    what: str
    detail: str
    by: str
    """Name of the person, or empty when the account was deleted"""
    at: datetime
