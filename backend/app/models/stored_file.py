"""Encrypted files on disk and their wrapped data keys (app.core.file_crypto).

The file on disk is named after `id` only. The row holds the only copy of the file's data key
(wrapped by a key derived from MASTER_KEY): deleting the row makes the file unreadable for good.
Rows go away with their scan and with their owner (ON DELETE CASCADE).
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, CheckConstraint, Enum, ForeignKey, LargeBinary, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base


class FileKind(StrEnum):
    QUARANTINE = "quarantine"  # the raw upload; never served, deleted after processing
    IMAGE = "image"  # the cleaned scan (NIfTI volume or re-encoded image)
    MASK = "mask"  # the segmentation mask (NIfTI)


class StoredFile(Base):
    __tablename__ = "stored_files"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    scan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[FileKind] = mapped_column(
        Enum(
            FileKind,
            name="file_kind",
            native_enum=False,
            create_constraint=True,
            length=32,
            values_callable=lambda kinds: [k.value for k in kinds],
        )
    )
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary)
    plaintext_bytes: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())

    __table_args__ = (CheckConstraint("plaintext_bytes >= 0", name="plaintext_bytes_non_negative"),)
