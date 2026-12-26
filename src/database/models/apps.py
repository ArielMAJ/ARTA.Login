from sqlalchemy import Boolean, ForeignKey, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from typing_extensions import Self

from src.configs.projects import IDLE_MINUTES, MAX_MINUTES, Project
from src.database.models.model_base import ModelBase


class App(ModelBase):
    """Something that people log in to, with accounts of its own."""

    __tablename__ = "apps"

    slug: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    """Goes in the tokens, so it never changes"""
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    app_url: Mapped[str] = mapped_column(String(255), nullable=False)
    login_methods: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    redirect_uris: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb"), nullable=False
    )
    """The only places that receive the answer of a login with the ARTA account"""
    login_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    """Page of the app that begins that login by itself, for the list of apps"""
    idle_minutes: Mapped[int] = mapped_column(
        Integer, default=IDLE_MINUTES, nullable=False
    )
    max_minutes: Mapped[int] = mapped_column(
        Integer, default=MAX_MINUTES, nullable=False
    )
    one_login: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    who_registers: Mapped[str] = mapped_column(
        String(10), default="everyone", server_default="everyone", nullable=False
    )
    who_enters: Mapped[str] = mapped_column(
        String(10), default="everyone", server_default="everyone", nullable=False
    )
    allowed_emails: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb"), nullable=False
    )
    max_accounts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_online: Mapped[int | None] = mapped_column(Integer, nullable=True)

    @classmethod
    async def get_by_key(cls, key_hash: str) -> Self | None:
        return await cls.get(
            cls.id == AppKey.app_id, AppKey.key_hash == key_hash, cls.is_active
        )

    def as_project(self) -> Project:
        return Project(
            id=self.slug,
            app_id=self.id,
            name=self.name,
            app_url=self.app_url,
            login_methods=tuple(self.login_methods),
            idle_minutes=self.idle_minutes,
            max_minutes=self.max_minutes,
            one_login=self.one_login,
            who_registers=self.who_registers,
            who_enters=self.who_enters,
            allowed_emails=frozenset(self.allowed_emails),
            max_accounts=self.max_accounts,
            max_online=self.max_online,
        )


class AppKey(ModelBase):
    """Of the server of an app. It can have two, while one replaces the other."""

    __tablename__ = "app_keys"

    app_id: Mapped[int] = mapped_column(
        ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
