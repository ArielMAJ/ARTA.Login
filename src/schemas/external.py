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
        description="Whether to send the link to confirm the email, when the provider "
        "doesn't say that it is surely of the person",
    )


class ExternalProof(ExternalTicket):
    """One way to show that the account that already exists is of the same person."""

    password: str | None = Field(None, max_length=128)
    login: ExternalCode | None = Field(
        None, description="With another account, which already opens this one"
    )
    email_code: str | None = Field(
        None, max_length=20, description="The one that `/auth/external/code` sent"
    )

    def is_one(self) -> bool:
        """Not a validator, as its error would repeat the password"""
        given = (self.password, self.login, self.email_code)
        return sum(proof is not None for proof in given) == 1


class ExternalOpened(BaseModel):
    access_token: str | None = None
    expires_at: datetime | None = None
    missing: str | None = Field(
        None,
        description="`password` when an account already has this email, and `ways` says "
        "how to show that it is theirs. `account` when it has to be created",
    )
    ways: list[str] = Field(
        [],
        description="`arta`, `google`, `apple` or `github`, that already open it, `password`, "
        "and `email`, which is a code sent to it",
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
