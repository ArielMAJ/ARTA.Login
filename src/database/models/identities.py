from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.database.models.model_base import ModelBase


class Identity(ModelBase):
    """An account of somewhere else that opens the account of an app."""

    __tablename__ = "identities"
    __table_args__ = (
        UniqueConstraint(
            "app_id", "provider", "subject", name="uq_identities_app_subject"
        ),
        UniqueConstraint("user_id", "provider", name="uq_identities_user_provider"),
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    app_id: Mapped[int] = mapped_column(
        ForeignKey("apps.id", ondelete="CASCADE"), nullable=False
    )
    """The one of the user, here for the database to guarantee that there is only one"""
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    """What never changes there. Never the email, which can pass to someone else"""
