from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.database.models.model_base import ModelBase


class EmailToken(ModelBase):
    """
    What makes the link of an email work. Only its hash is here, so who reads the
    database can't use it.
    """

    __tablename__ = "email_tokens"
    # One of each, so asking for another link makes the previous one stop working
    __table_args__ = (
        UniqueConstraint("user_id", "purpose", name="uq_email_tokens_user_purpose"),
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)
    """confirm or reset"""
    token_hash: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
