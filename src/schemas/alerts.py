from pydantic import BaseModel

from src.schemas.projects import ByIn


class AlertsOut(BaseModel):
    signups: bool
    """An email at each new account"""


class AlertsIn(ByIn):
    signups: bool
