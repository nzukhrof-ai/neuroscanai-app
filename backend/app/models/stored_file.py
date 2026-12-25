"""Encrypted files on disk and their wrapped data keys (app.core.file_crypto).

The file on disk is named after `id` only. The row holds the only copy of the file's data key
(wrapped by a key derived from MASTER_KEY): deleting the row makes the file unreadable for good.
Rows go away with their scan and with their owner (ON DELETE CASCADE).
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    LargeBinary,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base
from app.models.scan import UploadFormat


class FileKind(StrEnum):
    QUARANTINE = "quarantine"  # the raw upload; never served, deleted after processing
    IMAGE = "image"  # the cleaned scan (NIfTI volume or re-encoded image)
    MASK = "mask"  # the segmentation mask (NIfTI)
    REPORT = "report"  # the report with its sentence checks (JSON, app/reports/contract.py)
    MESH = "mesh"  # the surfaces of the 3D view (app/services/mesh.py)


class MriSequence(StrEnum):
    """Which MRI sequence an image is. One scan can hold one image of each (D94)."""

    T1 = "t1"
    T1C = "t1c"  # T1 with contrast
    T2 = "t2"
    FLAIR = "flair"


# Until Phase 3 an upload is one image and nobody says which sequence it is: this label is an
# assumption that fills the slot, not something read from the scan. Do not show it as a fact.
DEFAULT_SEQUENCE = MriSequence.T1C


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
    # Set for every image, never for a mask (one mask covers all sequences of a scan), a
    # report or a mesh. A quarantine file may carry one, for uploads that name theirs (Phase 3).
    sequence: Mapped[MriSequence | None] = mapped_column(
        Enum(
            MriSequence,
            name="mri_sequence",
            native_enum=False,
            create_constraint=True,
            length=32,
            values_callable=lambda sequences: [s.value for s in sequences],
        )
    )
    # Quarantine files only: the format found from the file's first bytes. Each file of a 3D study
    # has its own (D177). Null for quarantine files stored before migration 0009: the scan's then.
    upload_format: Mapped[UploadFormat | None] = mapped_column(
        Enum(
            UploadFormat,
            name="upload_format",
            native_enum=False,
            create_constraint=True,
            length=32,
            values_callable=lambda formats: [f.value for f in formats],
        )
    )
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary)
    plaintext_bytes: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())

    __table_args__ = (
        CheckConstraint("plaintext_bytes >= 0", name="plaintext_bytes_non_negative"),
        CheckConstraint(
            "(kind <> 'image' OR sequence IS NOT NULL) "
            "AND (kind NOT IN ('mask', 'report', 'mesh') OR sequence IS NULL)",
            name="sequence_matches_kind",
        ),
        CheckConstraint(
            "kind = 'quarantine' OR upload_format IS NULL", name="upload_format_only_in_quarantine"
        ),
        Index(
            "uq_stored_files_scan_image_sequence",
            "scan_id",
            "sequence",
            unique=True,
            postgresql_where=text("kind = 'image'"),
        ),
        Index(
            "uq_stored_files_scan_mesh",
            "scan_id",
            unique=True,
            postgresql_where=text("kind = 'mesh'"),
        ),
        # A 3D study holds one raw file per sequence (D177).
        Index(
            "uq_stored_files_scan_quarantine_sequence",
            "scan_id",
            "sequence",
            unique=True,
            postgresql_where=text("kind = 'quarantine' AND sequence IS NOT NULL"),
        ),
    )
