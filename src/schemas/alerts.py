from pydantic import BaseModel

from src.schemas.projects import ByIn


class AlertsOut(BaseModel):
    signups: bool
    """An email at each new account"""
    limits: bool
    """An email when an app reaches one of its limits"""


class AlertsIn(ByIn):
    """What is missing stays as it is"""

    signups: bool | None = None
    limits: bool | None = None
