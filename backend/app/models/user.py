"""User accounts."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Enum,
    Index,
    LargeBinary,
    String,
    Uuid,
    exists,
    func,
    select,
    text,
)
from sqlalchemy.orm import Mapped, column_property, mapped_column, validates

from app.core.emails import normalize_email
from app.core.time import utcnow
from app.db.base import Base
from app.models.external_identity import ExternalIdentity
from app.models.profile_photo import ProfilePhotoRecord


class UserRole(StrEnum):
    CLINICIAN = "clinician"
    RESEARCHER = "researcher"
    ADMIN = "admin"


class User(Base):
    __tablename__ = "users"

    # Random UUID, never 1, 2, 3 (SECURITY.md section 5).
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320))
    # Optional, set in Settings (D231). Shown to its owner only; without it the email is shown.
    full_name: Mapped[str | None] = mapped_column(String(120))
    # None for accounts created through Sign in with Google; a password reset can add one.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(
        Enum(
            UserRole,
            name="user_role",
            native_enum=False,
            create_constraint=True,
            length=32,
            values_callable=lambda roles: [r.value for r in roles],
        ),
        default=UserRole.CLINICIAN,
    )
    email_verified_at: Mapped[datetime | None]
    failed_login_count: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    locked_until: Mapped[datetime | None]
    consented_at: Mapped[datetime]
    # Authenticator app (TOTP). The secret is encrypted (app.core.crypto, context
    # "users.totp_secret:<id>"). A secret without totp_enabled_at is a setup not yet confirmed.
    totp_secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    totp_enabled_at: Mapped[datetime | None]
    # The 30-second time step of the last accepted code; that code and older ones are refused.
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)
    password_changed_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    # Closed the dashboard's "Turn on two-factor" banner: never shown again (D250).
    two_factor_tip_dismissed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=func.now(), onupdate=utcnow
    )

    if TYPE_CHECKING:
        has_google: Mapped[bool]  # set below the class

    __table_args__ = (
        # The stored email is always lowercase, and unique in that form.
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        Index("uq_users_email_lower", func.lower(email), unique=True),
        CheckConstraint("failed_login_count >= 0", name="failed_login_count_non_negative"),
        CheckConstraint(
            "totp_enabled_at IS NULL OR totp_secret_enc IS NOT NULL", name="totp_enabled_has_secret"
        ),
        # Admins must have the authenticator app on (SECURITY.md section 2), enforced here too.
        CheckConstraint("role <> 'admin' OR totp_enabled_at IS NOT NULL", name="admin_has_totp"),
    )

    @validates("email")
    def _normalize_email(self, _key: str, value: str) -> str:
        return normalize_email(value)

    @property
    def is_email_verified(self) -> bool:
        return self.email_verified_at is not None

    @property
    def has_password(self) -> bool:
        return self.password_hash is not None

    @property
    def has_totp(self) -> bool:
        return self.totp_enabled_at is not None

    @property
    def suggest_two_factor(self) -> bool:
        """The dashboard's banner (D250): never for an account that signs in with Google."""
        return not (self.has_totp or self.has_google or self.two_factor_tip_dismissed_at)


# When the profile photo last changed, null without one (D248). Read with the user; the photo itself
# never is.
User.photo_changed_at = column_property(
    select(ProfilePhotoRecord.updated_at)
    .where(ProfilePhotoRecord.user_id == User.id)
    .correlate_except(ProfilePhotoRecord)
    .scalar_subquery()
)

# A Google account is linked (D250).
User.has_google = column_property(
    exists()
    .where(ExternalIdentity.user_id == User.id)
    .correlate_except(ExternalIdentity)
    .label("has_google")
)
