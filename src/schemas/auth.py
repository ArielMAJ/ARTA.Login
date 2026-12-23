from datetime import datetime
from typing import Union

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from src.schemas.user import PasswordRules


class Token(BaseModel):
    access_token: str
    token_type: str
    expires_at: datetime


class TokenData(BaseModel):
    email: Union[str, None] = None


class VerifyTokenResponse(BaseModel):
    valid: bool
    reason: str | None = None


class EmailIn(BaseModel):
    email: EmailStr = Field(..., max_length=255)

    @field_validator("email", mode="before")
    def email_parser(cls, email: str) -> str:
        return email.strip().lower() if isinstance(email, str) else email


class LinkToken(BaseModel):
    """What comes after `#token=` in the link of an email."""

    # An error would repeat it
    model_config = ConfigDict(hide_input_in_errors=True)

    token: str = Field(..., min_length=20, max_length=100)


class NewPassword(PasswordRules, LinkToken):
    pass
