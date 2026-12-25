"""What the backoffice asks and hears about the apps."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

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


class ProjectChange(ByIn):
    name: Text
    url: Text
    methods: Annotated[list[Annotated[str, Field(max_length=20)]], Field(max_length=10)]
    redirects: Annotated[list[Text], Field(max_length=20)]
    login_url: Text = ""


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
    keys: list[KeyOut]


class ChangeOut(BaseModel):
    what: str
    detail: str
    by: str
    """Name of the person, or empty when the account was deleted"""
    at: datetime
