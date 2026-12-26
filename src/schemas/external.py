from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from src.configs.projects import LoginMethod


class ExternalProvider(BaseModel):
    provider: LoginMethod = LoginMethod.ARTA


class ExternalCode(BaseModel):
    """What came back from the site, and what only who began the login has."""

    model_config = ConfigDict(hide_input_in_errors=True)

    code: str = Field(..., min_length=20, max_length=100)
    code_verifier: str = Field(..., pattern=r"^[A-Za-z0-9._~-]{43,128}$")
    redirect_uri: str = Field(..., max_length=255)


class ExternalTicket(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    ticket: str = Field(..., min_length=20, max_length=100)


class ExternalNewAccount(ExternalTicket):
    send_email: bool = Field(
        True,
        description="Whether to send the link to confirm the email, when Google or Apple "
        "doesn't say that it is surely of the person",
    )


class ExternalTicketAndPassword(ExternalTicket):
    password: str = Field(..., max_length=128)


class ExternalOpened(BaseModel):
    access_token: str | None = None
    expires_at: datetime | None = None
    missing: str | None = Field(
        None,
        description="`password` of the account that has this email, or `account`, which "
        "has to be created",
    )
    ticket: str | None = Field(None, description="To go on, for 10 minutes")
    email: str | None = None
    is_email_sent: bool | None = Field(
        None,
        description="Of a new account, false when the link to confirm the email "
        "couldn't be sent",
    )


class ExternalLogins(BaseModel):
    providers: list[str]
    has_password: bool
