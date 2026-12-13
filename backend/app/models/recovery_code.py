"""One-time recovery codes for accounts with the authenticator app on (SECURITY.md section 2).

Ten per user, shown once. Each code has 80 random bits, so a plain SHA-256 is enough to store it:
unlike a password it cannot be guessed from a list, and trying all 2^80 values is out of reach.
"""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, LargeBinary, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base


class RecoveryCode(Base):
    __tablename__ = "recovery_codes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    code_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    used_at: Mapped[datetime | None]
