"""Request and response bodies for /auth. Unknown fields are refused (SECURITY.md section 6)."""

import uuid
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    ValidationInfo,
    field_validator,
)

from app.core.emails import normalize_email
from app.core.passwords import MAX_LENGTH, password_problems
from app.models import UserRole

Email = Annotated[EmailStr, AfterValidator(normalize_email)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegisterIn(StrictModel):
    email: Email
    password: str = Field(max_length=MAX_LENGTH)
    # Admin accounts are never self-registered (they need 2FA, M2).
    role: Literal["clinician", "researcher"] = "clinician"
    # The privacy notice must be accepted (SECURITY.md section 11).
    consent: Literal[True]

    @field_validator("password")
    @classmethod
    def _password_rules(cls, value: str, info: ValidationInfo) -> str:
        problems = password_problems(value, email=info.data.get("email"))
        if problems:
            raise ValueError(" ".join(problems))
        return value


class LoginIn(StrictModel):
    email: Email
    password: str = Field(min_length=1, max_length=MAX_LENGTH)


LinkToken = Annotated[str, Field(min_length=20, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class VerifyEmailIn(StrictModel):
    token: LinkToken


class ResendVerificationIn(StrictModel):
    email: Email


class PasswordResetRequestIn(StrictModel):
    email: Email


class PasswordResetConfirmIn(StrictModel):
    token: LinkToken
    # Length only here; the full password rules need the account's email and run after the
    # link is checked.
    password: str = Field(min_length=1, max_length=MAX_LENGTH)


class MessageOut(BaseModel):
    message: str


class CsrfOut(BaseModel):
    csrf_token: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    role: UserRole
