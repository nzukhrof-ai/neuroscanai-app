"""A user's profile photo (D248): one encrypted value per account, in a table of its own.

`sealed` holds the re-encoded JPEG, encrypted with a data key of this row only; `wrapped_key` is
that key, encrypted with a key derived from MASTER_KEY. The row goes away with its user.
"""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, LargeBinary, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base


class ProfilePhotoRecord(Base):
    __tablename__ = "profile_photos"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary)
    sealed: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
