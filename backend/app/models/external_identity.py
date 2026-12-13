"""Accounts at other providers linked to a user (Sign in with Google, SECURITY.md section 3).

A Google account is identified by its "sub" claim, which never changes; the email address can.
One Google account belongs to at most one user, and a user has at most one Google account.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Enum, ForeignKey, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base


class IdentityProvider(StrEnum):
    GOOGLE = "google"


class ExternalIdentity(Base):
    __tablename__ = "external_identities"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[IdentityProvider] = mapped_column(
        Enum(
            IdentityProvider,
            name="identity_provider",
            native_enum=False,
            create_constraint=True,
            length=32,
            values_callable=lambda providers: [p.value for p in providers],
        )
    )
    subject: Mapped[str] = mapped_column(String(255))
    # The provider's email at the last sign-in, for display; never used to find the user.
    email: Mapped[str] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    last_used_at: Mapped[datetime | None]

    __table_args__ = (
        UniqueConstraint("provider", "subject"),
        UniqueConstraint("user_id", "provider"),
    )
