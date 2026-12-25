from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.database.models.model_base import ModelBase


class SigningKey(ModelBase):
    """
    Signs what says to the apps who the person is. They check it with the public part.
    """

    __tablename__ = "signing_keys"

    kid: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    private_key: Mapped[str] = mapped_column(Text, nullable=False)
    """Encrypted with a key that comes from SECRET_KEY"""
    public_jwk: Mapped[dict] = mapped_column(JSONB, nullable=False)


class Consent(ModelBase):
    """The person let this app know who they are, so it doesn't ask again."""

    __tablename__ = "consents"
    __table_args__ = (
        UniqueConstraint("user_id", "app_id", name="uq_consents_user_app"),
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    app_id: Mapped[int] = mapped_column(
        ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True
    )
