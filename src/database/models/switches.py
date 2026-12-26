from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column

from src.database.models.model_base import ModelBase

SIGNUP_EMAILS = "signup_emails"
LIMIT_EMAILS = "limit_emails"


class Switch(ModelBase):
    """What the backoffice turns on and off for the whole platform."""

    __tablename__ = "switches"

    name: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    is_on: Mapped[bool] = mapped_column(Boolean, nullable=False)
    changed_by: Mapped[str] = mapped_column(String(60), nullable=False)
