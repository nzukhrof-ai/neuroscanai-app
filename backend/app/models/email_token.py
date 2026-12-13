"""Single-use tokens sent by email (verify email, reset password). Only a hash is stored."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Enum, ForeignKey, Index, LargeBinary, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base


class EmailTokenPurpose(StrEnum):
    VERIFY_EMAIL = "verify_email"
    # A label, not a secret: the S105/B105 markers mark the line as reviewed.
    RESET_PASSWORD = "reset_password"  # noqa: S105  # nosec B105


class EmailToken(Base):
    __tablename__ = "email_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    purpose: Mapped[EmailTokenPurpose] = mapped_column(
        Enum(
            EmailTokenPurpose,
            name="email_token_purpose",
            native_enum=False,
            create_constraint=True,
            length=32,
            values_callable=lambda purposes: [p.value for p in purposes],
        )
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]

    __table_args__ = (Index("ix_email_tokens_user_id_purpose", "user_id", "purpose"),)
