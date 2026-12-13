"""User accounts."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, Enum, Index, String, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.core.emails import normalize_email
from app.core.time import utcnow
from app.db.base import Base


class UserRole(StrEnum):
    CLINICIAN = "clinician"
    RESEARCHER = "researcher"
    ADMIN = "admin"


class User(Base):
    __tablename__ = "users"

    # Random UUID, never 1, 2, 3 (SECURITY.md section 5).
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320))
    password_hash: Mapped[str] = mapped_column(String(255))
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
    password_changed_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=func.now(), onupdate=utcnow
    )

    __table_args__ = (
        # The stored email is always lowercase, and unique in that form.
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        Index("uq_users_email_lower", func.lower(email), unique=True),
        CheckConstraint("failed_login_count >= 0", name="failed_login_count_non_negative"),
    )

    @validates("email")
    def _normalize_email(self, _key: str, value: str) -> str:
        return normalize_email(value)

    @property
    def is_email_verified(self) -> bool:
        return self.email_verified_at is not None
