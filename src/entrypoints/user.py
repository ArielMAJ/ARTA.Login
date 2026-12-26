from typing import Annotated, List

from fastapi import APIRouter, Depends

from src.database.models.users import User
from src.exceptions.http_exceptions import (
    InvalidPermissionLevelException,
    WrongPasswordException,
)
from src.schemas.user import (
    EmailsIn,
    LanguagesOut,
    PasswordConfirmation,
    UserOut,
    UserRegister,
    UserRegistered,
    UserUpdate,
)
from src.services.auth import AuthService
from src.services.signup_service import SignupService
from src.services.user_service import UserService
from src.utils.auth_util import verify_password_of
from src.utils.languages import CurrentLanguage
from src.utils.projects import CurrentProject, OwnLoginProject
from src.utils.rate_limits import PASSWORD, REGISTER
from src.utils.visitors import CurrentVisitor

router = APIRouter()


async def require_password(user: User, password: str | None) -> None:
    """A stolen session isn't enough to take or delete the account."""
    await PASSWORD.consume(str(user.id))
    if not await verify_password_of(password or "", user.password):
        raise WrongPasswordException()


@router.get("/", response_model=List[UserOut])
async def get_users(
    project: CurrentProject,
    current_user: Annotated[User, Depends(AuthService.get_current_active_user)],
) -> List[UserOut]:
    """
    Retrieve a list of all users.

    Returns:
        List[User]: A list of User objects.
    """
    if not current_user.can_read_all:
        raise InvalidPermissionLevelException()
    return await UserService(project).get_all()


@router.get("/me", response_model=UserOut)
async def read_user_me(
    project: CurrentProject,
    current_user: Annotated[User, Depends(AuthService.get_current_active_user)],
    language: CurrentLanguage,
):
    """
    Retrieve the currently authenticated user by Bearer token. With `Accept-Language`,
    also keeps the language for the emails of this person.
    """
    if not current_user.can_read_own:
        raise InvalidPermissionLevelException()
    await UserService(project).remember_language(current_user, language)
    return current_user


@router.post("/languages", response_model=LanguagesOut)
async def get_languages(
    project: CurrentProject,
    _: Annotated[User, Depends(AuthService.get_current_active_user)],
    people: EmailsIn,
):
    """To write to each person in their language. Only with a login."""
    return LanguagesOut(
        languages=await UserService(project).languages_of(people.emails)
    )


@router.get("/{user_id}", response_model=UserOut)
async def get_user(
    project: CurrentProject,
    current_user: Annotated[User, Depends(AuthService.get_current_active_user)],
    user_id: int,
) -> UserOut:
    """
    Retrieve a user by ID.

    Args:
        user_id (int): The ID of the user.

    Returns:
        User: The User object.
    """
    if current_user.id == user_id and current_user.can_read_own:
        return current_user
    if not current_user.can_read_all:
        raise InvalidPermissionLevelException()
    return await UserService(project).get_user(user_id)


@router.post(
    "/register",
    response_model=UserRegistered,
)
async def create_default_user(
    project: OwnLoginProject,
    user: UserRegister,
    language: CurrentLanguage,
    visitor: CurrentVisitor,
):
    """
    Create a new default user.

    Args:
        user (UserRegister): The user data.

    Returns:
        User: The created User object.
    """
    await REGISTER.consume(project.id)
    created = await UserService(project).create_default_user(user, language)
    await SignupService.tell(project, created, visitor)
    return created


@router.put("/{user_id}", response_model=None)
async def update_user(
    project: CurrentProject,
    current_user: Annotated[User, Depends(AuthService.get_current_active_user)],
    user_id: int,
    user: UserUpdate,
) -> None:
    """
    Update a user by ID.

    Args:
        user_id (int): The ID of the user.
        user (UserUpdate): The updated user data.

    Returns:
        User: The updated User object.
    """
    if current_user.id == user_id and current_user.can_update_own:
        await require_password(current_user, user.current_password)
        return await UserService(project).update_user(user_id, user)
    if not current_user.can_update_all:
        raise InvalidPermissionLevelException()
    await UserService(project).require_below(current_user, user_id)
    return await UserService(project).update_user(user_id, user)


@router.delete("/{user_id}", response_model=None)
async def delete_user(
    project: CurrentProject,
    current_user: Annotated[User, Depends(AuthService.get_current_active_user)],
    user_id: int,
    confirmation: PasswordConfirmation | None = None,
) -> None:
    """
    Delete a user by ID. Your own account needs your password.

    Args:
        user_id (int): The ID of the user.
    """
    if current_user.id == user_id and current_user.can_delete_own:
        await require_password(
            current_user, confirmation.current_password if confirmation else None
        )
        return await UserService(project).delete_user(user_id)
    if not current_user.can_delete_all:
        raise InvalidPermissionLevelException()
    await UserService(project).require_below(current_user, user_id)
    return await UserService(project).delete_user(user_id)
