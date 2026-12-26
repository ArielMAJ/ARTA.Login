from typing import Dict, List, Union

from fastapi.concurrency import run_in_threadpool
from fastapi_async_sqlalchemy import db

from src.configs.projects import Project
from src.database.models.user_types import UserType
from src.database.models.users import User
from src.exceptions.http_exceptions import (
    EmailNotSentException,
    InvalidPermissionLevelException,
    NotFoundException,
    UserAlreadyRegistereException,
)
from src.schemas.user import UserRegister, UserUpdate
from src.services.access_service import AccessService
from src.services.email_link_service import EmailLinkService
from src.services.limit_service import Limit, LimitService
from src.services.notification_service import NotificationService
from src.utils.auth_util import get_password_hash
from src.utils.enums import UserTypeEnum


class UserService:
    def __init__(self, project: Project):
        """Only the accounts of this one exist for whoever is asking."""
        self.project = project

    async def get_all(self) -> List[User]:
        """
        Retrieve a list of all users.

        Returns:
            List[User]: A list of User objects.
        """
        return await User.get_all(User.app_id == self.project.app_id)

    async def get_user(self, user_id: int) -> User:
        """
        Retrieve a user by ID.

        Args:
            user_id (int): The ID of the user.

        Returns:
            User: The User object.
        """
        user: Union[User, None] = await User.get(
            User.id == user_id, User.app_id == self.project.app_id
        )
        if not user:
            raise NotFoundException(User)
        return user

    async def create_default_user(
        self, user: UserRegister, language: str | None = None, flow_id: str = ""
    ) -> User:
        """
        Create a new user.

        Args:
            user (UserRegister): The user data.

        Returns:
            User: The created User object.
        """
        if await User.get_by_email(user.email, self.project.app_id):
            raise UserAlreadyRegistereException(user.email)
        is_last = await AccessService.require_register(self.project, user.email)
        user_type: UserType = await UserType.get_by_title(UserTypeEnum.USER)
        if not user_type:
            raise NotFoundException(UserType)
        emails = NotificationService.settings_of(self.project)
        created = await User.new(
            app_id=self.project.app_id,
            user_type_id=user_type.id,
            # Also without emails: nobody showed that it is theirs
            is_email_confirmed=False,
            language=language,
            **user.model_dump(exclude={"send_email"}),
        )
        if is_last:
            await LimitService.reached(self.project, Limit.ACCOUNTS)
        if emails and user.send_email:
            try:
                await EmailLinkService.send_confirmation(
                    self.project, created, flow_id=flow_id
                )
            except EmailNotSentException:
                pass  # The account exists, and can ask for another email
        return created

    async def remember_language(self, user: User, language: str | None) -> None:
        if language and language != user.language:
            await user.update(language=language)

    async def languages_of(self, emails: List[str]) -> Dict[str, Union[str, None]]:
        """
        For who writes to them. Doesn't say who has an account: it is the same as for
        someone whose language isn't known.
        """
        known = {
            user.email: user.language
            for user in await User.get_all(
                User.email.in_({e.lower() for e in emails}),
                User.app_id == self.project.app_id,
            )
        }
        return {email: known.get(email.lower()) for email in emails}

    async def require_below(self, current_user: User, user_id: int) -> None:
        """Only a super admin changes the account of another admin."""
        if not current_user.is_super_admin and (await self.get_user(user_id)).is_admin:
            raise InvalidPermissionLevelException()

    async def update_user(self, user_id: int, updated_user: UserUpdate):
        """
        Update a user by ID.

        Args:
            user_id (int): The ID of the user.
            user (UserUpdate): The updated user data.

        Returns:
            User: The updated User object.
        """
        user: User = await self.get_user(user_id)
        if user.email != updated_user.email:
            if await User.get_by_email(updated_user.email, self.project.app_id):
                raise UserAlreadyRegistereException(updated_user.email)
            # Nobody confirmed the new one, and the old one can't change this account
            await EmailLinkService.forget_links(user_id)
            await user.update(is_email_confirmed=False)
        return await user.update(
            **updated_user.model_dump(exclude={"current_password"}),
            # Ends every session, also the ones of whoever had the old password
            session_version=user.session_version + 1,
        )

    async def change_password(
        self, user: User, password: str, language: str | None = None
    ) -> None:
        """Logs out everywhere, and no link that was already sent changes it back."""
        email, name = user.email, user.name
        await EmailLinkService.forget_reset(user.id)
        await user.update(
            password=await run_in_threadpool(get_password_hash, password),
            session_version=user.session_version + 1,
        )
        await db.session.commit()
        await EmailLinkService.tell_password_changed(
            self.project, email, name, language
        )

    async def delete_user(self, user_id: int):
        """
        Delete a user by ID.

        Args:
            user_id (int): The ID of the user.
        """

        user: User = await self.get_user(user_id)
        await user.delete()
        return {"message": "User deleted successfully"}
