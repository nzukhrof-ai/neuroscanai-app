"""Request and response bodies for /auth. Unknown fields are refused (SECURITY.md section 6)."""

import unicodedata
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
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
    full_name: str | None
    role: UserRole
    two_factor_enabled: bool = Field(validation_alias="has_totp")
    # False for accounts created with Google; the settings page offers "set a password" (reset).
    has_password: bool
    photo_changed_at: datetime | None  # null: no photo (D248)
    suggest_two_factor: bool  # show the dashboard's "Turn on two-factor" banner (D250)


# What a refused name says. Fixed texts, so an error never repeats what was typed.
NAME_ERRORS = {"full_name": "Use at most 120 characters, letters and signs only."}
NAME_NOT_VALID = "This name is not valid."


def _one_line(value: object) -> object:
    """Without outer or double spaces; an empty box is the same as no name."""
    if not isinstance(value, str):
        return value
    return " ".join(unicodedata.normalize("NFC", value).split()) or None


def _printable(value: str | None) -> str | None:
    if value is not None and not value.isprintable():
        raise ValueError("characters that cannot be shown")
    return value


class FullNameIn(StrictModel):
    """Null or an empty text removes the name."""

    full_name: Annotated[
        Annotated[str, Field(max_length=120)] | None,
        BeforeValidator(_one_line),
        AfterValidator(_printable),
    ]


class GooglePendingOut(BaseModel):
    """What the "finish" page after Google shows: link with a password, or finish sign-up."""

    kind: Literal["link", "sign_up"]
    email: str


class GoogleLinkIn(StrictModel):
    password: str = Field(min_length=1, max_length=MAX_LENGTH)


class GoogleSignUpIn(StrictModel):
    role: Literal["clinician", "researcher"]
    consent: Literal[True]


class CodeRequiredOut(BaseModel):
    """Sign-in step 1 done: the password was right, a code from the app is needed next."""

    code_required: Literal[True] = True
    detail: str


# A 6-digit code from the app, or a recovery code (XXXX-XXXX-XXXX-XXXX; spaces, hyphens, case free).
Code = Annotated[str, Field(min_length=6, max_length=24, pattern=r"^[0-9A-Za-z -]+$")]
# Accounts without a password (Google only) leave it out and must have signed in recently.
CurrentPassword = Annotated[str | None, Field(default=None, min_length=1, max_length=MAX_LENGTH)]


class LoginCodeIn(StrictModel):
    code: Code
    # Skip the code on this browser for 30 days (D252). Has no effect for admins.
    remember_device: bool = False


class RememberedDevicesOut(BaseModel):
    count: int


class TwoFactorSetupIn(StrictModel):
    password: CurrentPassword


class TwoFactorSetupOut(BaseModel):
    otpauth_uri: str
    # For typing into the app by hand when the QR code cannot be scanned.
    secret: str


class TwoFactorConfirmIn(StrictModel):
    code: Code


class TwoFactorChangeIn(StrictModel):
    password: CurrentPassword
    code: Code


class OwnerProofIn(StrictModel):
    """It is really the owner: the password (if the account has one) and, with the authenticator
    app on, a code (app/api/owner_check.py)."""

    password: CurrentPassword
    code: Code | None = None


class DeleteAccountIn(OwnerProofIn):
    # The box "this cannot be undone", so that no other call can delete an account by accident.
    confirm: Literal[True]


class RecoveryCodesOut(BaseModel):
    recovery_codes: list[str]
    detail: str
