from typing import Annotated, List, Union

from fastapi import APIRouter, Depends, Query
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm

from src.database.models.users import User
from src.exceptions.http_exceptions import CredentialsException
from src.schemas.auth import EmailIn, LinkToken, NewPassword, Token, VerifyTokenResponse
from src.services.auth import AuthService
from src.services.email_link_service import EmailLinkService
from src.utils.enums import UserPermissionsEnum
from src.utils.rate_limits import CONFIRMATION, LOGIN, RESET

router = APIRouter()

MAX_EMAIL_LENGTH = 255

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token")


@router.post("/token", response_model=Token)
async def login_for_access_token(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
) -> Token:
    username = form_data.username.strip().lower()
    if len(username) > MAX_EMAIL_LENGTH or "\0" in username:
        raise CredentialsException()
    LOGIN.consume(username)
    user: Union[User, None] = await AuthService.authenticate_user(
        username, form_data.password
    )
    if not user:
        raise CredentialsException()
    access_token, expires_at = AuthService.create_access_token(
        # Also the number, since another person can have the same email later
        data={"sub": user.email, "uid": user.id, "ver": user.session_version}
    )
    return Token(access_token=access_token, token_type="bearer", expires_at=expires_at)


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
    user: Annotated[User, Depends(AuthService.get_current_active_user)],
) -> None:
    """Sends another link to confirm the email. The previous one stops working."""
    CONFIRMATION.consume(str(user.id))
    await EmailLinkService.send_confirmation(user)


@router.post("/email-confirmation/confirm", status_code=204)
async def confirm_email(link: LinkToken) -> None:
    await EmailLinkService.confirm(link.token)


@router.post("/password-reset", status_code=204)
async def request_password_reset(request: EmailIn) -> None:
    """
    Sends a link to choose a new password. The answer is the same whether or not there
    is an account with this email.
    """
    RESET.consume(request.email)
    await EmailLinkService.request_reset(request.email)


@router.post("/password-reset/confirm", status_code=204)
async def reset_password(new: NewPassword) -> None:
    """Changes the password and ends every session."""
    await EmailLinkService.reset(new.token, new.password)
