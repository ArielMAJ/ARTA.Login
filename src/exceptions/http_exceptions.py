from fastapi import HTTPException, status

from src.database.models.model_base import ModelBase


class UserAlreadyRegistereException(HTTPException):
    def __init__(self, email: str):
        """
        Exception raised when a user is already registered.
        Args:
            email (str): The email of the user.
        """
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=[{"msg": f"User email '{email}' already registered"}],
        )


class UserTypeAlreadyRegisteredException(HTTPException):
    def __init__(self, type: str):
        """
        Exception raised when a user type is already registered.
        Args:
            type (str): The user type.
        """
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=[{"msg": f"User type '{type}' already registered"}],
        )


class NotFoundException(HTTPException):
    def __init__(self, model: ModelBase):
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=[{"msg": f"{model.__name__} not found"}],
        )


class CredentialsException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=[{"msg": "Could not validate credentials"}],
            headers={"WWW-Authenticate": "Bearer"},
        )


class LoggedInElsewhereException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=[{"type": "replaced", "msg": "You logged in somewhere else."}],
            headers={"WWW-Authenticate": "Bearer"},
        )


class UnknownProjectException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=[{"type": "project", "msg": "Unknown or missing API-KEY."}],
        )


class MethodNotAllowedException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=[
                {"type": "method", "msg": "This app doesn't have this type of login."}
            ],
        )


class SessionsUnavailableException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=[{"msg": "The login service is not available. Try again soon."}],
        )


class InvalidPermissionLevelException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=[{"msg": "Invalid level of permissions"}],
        )


class WrongPasswordException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=[{"msg": "Your current password is wrong."}],
        )


class InvalidLinkException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=[
                {
                    "msg": "This link was already used or is too old. Ask for another one."
                }
            ],
        )


EMAIL_NOT_SENT = "email_not_sent"
"""For the apps to say it, instead of a problem with the login"""


class EmailsNotAvailableException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=[{"type": EMAIL_NOT_SENT, "msg": "This system can't send emails."}],
        )


class EmailNotSentException(HTTPException):
    def __init__(self, too_many: bool = False):
        super().__init__(
            status_code=(
                status.HTTP_429_TOO_MANY_REQUESTS
                if too_many
                else status.HTTP_503_SERVICE_UNAVAILABLE
            ),
            detail=[
                {
                    "type": EMAIL_NOT_SENT,
                    "msg": (
                        "Too many emails were sent. Try again later."
                        if too_many
                        else "The email could not be sent. Try again soon."
                    ),
                }
            ],
        )


class EmailTooSoonException(HTTPException):
    """The same text of the other limits, which the apps already know."""

    def __init__(self, seconds: int):
        super().__init__(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=[
                {
                    "type": "email_too_soon",
                    "msg": f"Too many requests. Wait {seconds} seconds.",
                }
            ],
            headers={"Retry-After": str(seconds)},
        )


class NoEmailException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=[
                {
                    "type": "no_email",
                    "msg": "This account doesn't have an email that works here.",
                }
            ],
        )


class AlreadyConnectedException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail=[
                {
                    "type": "connected",
                    "msg": "One of these accounts is already connected to another.",
                }
            ],
        )


class OnlyLoginException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail=[
                {
                    "type": "only_login",
                    "msg": "This is the only way to log in to this account.",
                }
            ],
        )


class AnotherPersonException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=[
                {
                    "type": "another_account",
                    "msg": "That login doesn't open the account that has this email.",
                }
            ],
        )


class CodeOverException(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=[
                {
                    "type": "code_over",
                    "msg": "This code doesn't work anymore. Ask for another one.",
                }
            ],
        )


class NotLetInException(HTTPException):
    """The app doesn't take new accounts, or this person, for now. The type says why."""

    def __init__(self, why: str):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=[{"type": str(why), "msg": "This app doesn't let this account in."}],
        )
