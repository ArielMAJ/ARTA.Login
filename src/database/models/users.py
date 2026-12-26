from typing import TYPE_CHECKING, Union
from uuid import UUID

from sqlalchemy import ForeignKey, Index, String, Uuid, text, true
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing_extensions import Self

from src.database.models.model_base import ModelBase
from src.utils.auth_util import NO_PASSWORD
from src.utils.enums import UserTypeEnum

if TYPE_CHECKING:
    from src.database.models.user_types import UserType


class User(ModelBase):
    __tablename__ = "users"
    # One account for each email in each app, also with two sign-ups at the same time
    __table_args__ = (
        Index("uq_users_email_app", "email", text("coalesce(app_id, 0)"), unique=True),
    )

    is_email_sent = None
    """Only while it is created, and not saved: if the first email went out"""

    app_id: Mapped[Union[int, None]] = mapped_column(
        ForeignKey("apps.id"), nullable=True, index=True
    )
    """The only one where this account exists. Without it, it is an ARTA account"""

    public_id: Mapped[UUID] = mapped_column(
        Uuid,
        server_default=text("gen_random_uuid()"),
        nullable=False,
        unique=True,
        index=True,
    )
    """What other apps know it by, which never changes and says nothing"""

    name: Mapped[str] = mapped_column(
        String(255), nullable=False, unique=False, index=True
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    password: Mapped[str] = mapped_column(String(255), nullable=False)

    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)

    is_blocked: Mapped[bool] = mapped_column(default=False, nullable=False)

    is_email_confirmed: Mapped[bool] = mapped_column(
        default=True, server_default=true(), nullable=False
    )

    session_version: Mapped[int] = mapped_column(
        default=0, server_default=text("0"), nullable=False
    )
    """Goes in the tokens. Changing it ends every session."""

    language: Mapped[Union[str, None]] = mapped_column(String(35), nullable=True)
    """The last one that the person used, for the emails"""

    user_type_id: Mapped[int] = mapped_column(
        ForeignKey("user_types.id"), nullable=False, index=True
    )

    user_type_data: Mapped["UserType"] = relationship(lazy="joined")

    @classmethod
    async def get_by_email(
        cls, email: str, app_id: Union[int, None]
    ) -> Union[Self, None]:
        """Always of one app, as the same email can have an account in each."""
        return await cls.get(cls.email == email, cls.app_id == app_id)

    @property
    def has_password(self) -> bool:
        return self.password != NO_PASSWORD

    @property
    def can_enter(self) -> bool:
        return (
            not self.deleted_at
            and not self.is_blocked
            and self.is_active
            and self.user_type_data.can_login
        )

    @property
    def user_type_title(self) -> UserTypeEnum:
        return self.user_type_data.title

    @property
    def is_super_admin(self) -> bool:
        return self.user_type_title == UserTypeEnum.SUPER_ADMIN

    @property
    def is_admin(self) -> bool:
        return self.user_type_title == UserTypeEnum.ADMIN or self.is_super_admin

    @property
    def is_internal(self) -> bool:
        return self.user_type_title == UserTypeEnum.INTERNAL or self.is_admin

    @property
    def can_read_all(self) -> bool:
        return self.user_type_data.can_read_all

    @property
    def can_create_all(self) -> bool:
        return self.user_type_data.can_create_all

    @property
    def can_update_all(self) -> bool:
        return self.user_type_data.can_update_all

    @property
    def can_delete_all(self) -> bool:
        return self.user_type_data.can_delete_all

    @property
    def can_read_own(self) -> bool:
        return self.user_type_data.can_read_own

    @property
    def can_create_own(self) -> bool:
        return self.user_type_data.can_create_own

    @property
    def can_update_own(self) -> bool:
        return self.user_type_data.can_update_own

    @property
    def can_delete_own(self) -> bool:
        return self.user_type_data.can_delete_own

    @property
    def can_login(self) -> bool:
        return (
            self.user_type_data.can_login
            and self.user_type_data.title is not UserTypeEnum.BLOCKED
            and not self.is_blocked
            and self.is_active
            and not self.deleted_at
        )
