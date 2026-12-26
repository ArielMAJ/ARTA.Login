from typing import Annotated

from pydantic import BaseModel, EmailStr, Field, field_serializer, field_validator

from src.schemas.base_db_schema import BaseDBSchema
from src.schemas.user_type import UserTypeOut
from src.utils.auth_util import get_password_hash
from src.utils.common_passwords import is_common


class PasswordRules(BaseModel):
    password: str = Field(
        ...,
        min_length=8,
        max_length=128,
        description="Password must be between 8 and 128 characters, include at least"
        " one letter, one number, and one symbol",
        examples=["blue-Lamp-42", "S3cure!Password"],
    )

    @field_validator("password", mode="before")
    def strip_password(cls, password: str) -> str:
        return password.strip()

    @field_validator("password", mode="before")
    def validate_password(cls, password: str) -> str:
        if "\0" in password:
            raise ValueError("Password can't have this character.")
        if not any(char.isalpha() for char in password):
            raise ValueError("Password must contain at least one letter.")
        if not any(char.isdigit() for char in password):
            raise ValueError("Password must contain at least one number.")
        if all(char.isalnum() or char.isspace() for char in password):
            raise ValueError("Password must contain at least one symbol.")
        if is_common(password):
            raise ValueError("This password is too common. Choose another one.")
        return password


class NameRules(BaseModel):
    name: str = Field(
        ...,
        min_length=3,
        max_length=255,
        description="Name must be between 3 and 255 characters, only letters and "
        "spaces allowed, must contain at least one space",
        examples=["John Doe", "Jane Smith"],
    )

    @field_validator("name", mode="before")
    def validate_name(cls, name: str) -> str:
        name = name.strip()
        if len(name.split()) < 2:
            raise ValueError("Name must contain at least name and surname")
        if not all(char.isalpha() or char.isspace() for char in name):
            raise ValueError("Name must contain only letters and spaces")
        return name


class UserCreate(PasswordRules, NameRules):
    email: EmailStr = Field(
        ...,
        max_length=255,
        description="Email must be a valid email address",
    )

    @field_serializer("password")
    def hash_password(self, password: str) -> str:
        return get_password_hash(password)

    @field_validator("email", mode="before")
    def email_parser(cls, email: str) -> str:
        return email.strip().lower()


class UserUpdate(UserCreate):
    current_password: str | None = Field(
        None,
        max_length=128,
        description="Needed to change your own account, so that a stolen session isn't "
        "enough to take it",
    )


class PasswordConfirmation(BaseModel):
    current_password: str = Field("", max_length=128)


class UserRegister(UserCreate):
    send_email: bool = Field(
        True,
        description="Whether to send the link to confirm the email. Without it the "
        "account isn't confirmed, and can ask for a link later",
    )


class UserOut(BaseDBSchema):
    name: str
    email: str
    is_email_confirmed: bool
    language: str | None = Field(
        None, description="The last one that the person used, in any project"
    )


class UserRegistered(UserOut):
    is_email_sent: bool | None = Field(
        None,
        description="False when the link to confirm the email couldn't be sent. The "
        "account exists anyway, and can ask for another. None when there was no email",
    )


class EmailsIn(BaseModel):
    emails: list[Annotated[EmailStr, Field(max_length=255)]] = Field(..., max_length=50)


class LanguagesOut(BaseModel):
    languages: dict[str, str | None] = Field(
        ..., description="None both without an account and without a known language"
    )


class UserPermissionsOut(UserOut):
    user_type_data: UserTypeOut
