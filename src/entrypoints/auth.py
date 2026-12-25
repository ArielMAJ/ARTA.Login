from typing import Annotated, List, Union

from fastapi import APIRouter, Depends, Query
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm

from src.configs.envs import Config
from src.configs.projects import LoginMethod, WhoEnters, WhoRegisters
from src.database.models.users import User
from src.exceptions.http_exceptions import CredentialsException
from src.schemas.auth import (
    ArtaLogin,
    EmailIn,
    LinkToken,
    LoginMethodsOut,
    NewPassword,
    Token,
    VerifyTokenResponse,
)
from src.services.access_service import AccessService
from src.services.auth import AuthService, Login
from src.services.email_link_service import EmailLinkService
from src.services.session_service import SessionService
from src.utils.enums import UserPermissionsEnum
from src.utils.languages import CurrentLanguage
from src.utils.projects import CurrentProject, OwnLoginProject
from src.utils.rate_limits import CONFIRMATION, LOGIN, RESET

router = APIRouter()

MAX_EMAIL_LENGTH = 255

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token")


@router.post("/token", response_model=Token)
async def login_for_access_token(
    project: OwnLoginProject,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
) -> Token:
    username = form_data.username.strip().lower()
    if len(username) > MAX_EMAIL_LENGTH or "\0" in username:
        raise CredentialsException()
    await LOGIN.consume(f"{project.id} {username}")
    user: Union[User, None] = await AuthService.authenticate_user(
        project, username, form_data.password
    )
    if not user:
        raise CredentialsException()
    access_token, expires_at = await AuthService.start_session(project, user)
    return Token(access_token=access_token, token_type="bearer", expires_at=expires_at)


@router.get(
    "/methods", response_model=LoginMethodsOut, response_model_exclude_none=True
)
async def get_login_methods(project: CurrentProject) -> LoginMethodsOut:
    """The types of login that the app shows, as an admin can change them."""
    site, arta, registration = Config.ARTA_SITE_URL, None, None
    if site and project.app_id and LoginMethod.ARTA in project.login_methods:
        arta = ArtaLogin(authorize_url=f"{site}/oauth/authorize", client_id=project.id)
    if project.who_registers is not WhoRegisters.EVERYONE:
        registration = project.who_registers.value
    elif project.who_enters is WhoEnters.LIST:
        # Who can't log in can't create an account either
        registration = "list"
    if registration != "nobody" and await AccessService.is_full(project):
        registration = "full"
    return LoginMethodsOut(
        methods=project.login_methods, arta=arta, registration=registration
    )


@router.post("/logout", status_code=204)
async def log_out(
    project: CurrentProject,
    login: Annotated[Login, Depends(AuthService.get_current_login)],
) -> None:
    """The token stops working, wherever there is a copy of it."""
    await SessionService.end(project, login.user.id, login.id)


@router.get("/verify-token", response_model=VerifyTokenResponse)
async def verify_token(
    action_list: Annotated[List[UserPermissionsEnum], Query(alias="action")],
    user: Annotated[User, Depends(AuthService.get_current_active_user)],
):
    if not all(getattr(user, permission, False) for permission in action_list):
        missing = [
            permission
            for permission in action_list
            if not getattr(user, permission, False)
        ]
        return VerifyTokenResponse(
            valid=False,
            reason=f"Missing permission(s): {', '.join(missing)}",
        )
    return VerifyTokenResponse(valid=True)


@router.post("/email-confirmation", status_code=204)
async def send_email_confirmation(
    project: CurrentProject,
    user: Annotated[User, Depends(AuthService.get_current_active_user)],
    language: CurrentLanguage,
) -> None:
    """Sends another link to confirm the email. The previous one stops working."""
    await CONFIRMATION.consume(str(user.id))
    await EmailLinkService.send_confirmation(project, user, language)


@router.post("/email-confirmation/confirm", status_code=204)
async def confirm_email(project: CurrentProject, link: LinkToken) -> None:
    await EmailLinkService.confirm(project, link.token)


@router.post("/password-reset", status_code=204)
async def request_password_reset(
    project: OwnLoginProject, request: EmailIn, language: CurrentLanguage
) -> None:
    """
    Sends a link to choose a new password. The answer is the same whether or not there
    is an account with this email.
    """
    await RESET.consume(f"{project.id} {request.email}")
    await EmailLinkService.request_reset(project, request.email, language)


@router.post("/password-reset/confirm", status_code=204)
async def reset_password(
    project: OwnLoginProject, new: NewPassword, language: CurrentLanguage
) -> None:
    """Changes the password and ends every session."""
    await EmailLinkService.reset(project, new.token, new.password, language)
