from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from src.database.models.model_base import ModelBase


class AppChange(ModelBase):
    """What someone did in the panel. Never with a key."""

    __tablename__ = "app_changes"

    app_id: Mapped[int] = mapped_column(
        ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    """Empty when the account of who did it was deleted"""
    what: Mapped[str] = mapped_column(String(20), nullable=False)
    """One of the names in `changes` of the languages"""
    detail: Mapped[str] = mapped_column(String(255), nullable=False, default="")
