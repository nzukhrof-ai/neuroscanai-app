"""Uploaded scans and the state of their processing.

A scan always belongs to one user (`owner_id`). Every query for a scan filters by owner, so a
user asking for someone else's scan gets 404 (SECURITY.md section 5). The original file name is
never stored: names of scan files often contain the patient's name.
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
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base


def _enum(cls: type[StrEnum], name: str) -> Enum:
    return Enum(
        cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda members: [m.value for m in members],
    )


class ScanStatus(StrEnum):
    QUEUED = "queued"  # received, encrypted in quarantine, waiting for the worker
    PROCESSING = "processing"  # the worker is cleaning and analysing it
    DONE = "done"  # cleaned copy stored, facts card ready
    FAILED = "failed"  # could not be read or processed (error_code says why)
    REJECTED = "rejected"  # readable, but not accepted (e.g. not a brain MRI)


class UploadFormat(StrEnum):
    """Found from the file's first bytes (magic bytes), never from its name."""

    DICOM = "dicom"
    DICOM_ZIP = "dicom_zip"
    NIFTI = "nifti"
    NIFTI_GZ = "nifti_gz"
    PNG = "png"
    JPEG = "jpeg"


class InputType(StrEnum):
    VOLUME_3D = "3d_volume"
    IMAGE_2D = "2d_image"


class Scan(Base):
    __tablename__ = "scans"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[ScanStatus] = mapped_column(
        _enum(ScanStatus, "scan_status"), default=ScanStatus.QUEUED
    )
    upload_format: Mapped[UploadFormat] = mapped_column(_enum(UploadFormat, "upload_format"))
    # Known once the worker has read the file (a single DICOM file can be 2D or 3D).
    input_type: Mapped[InputType | None] = mapped_column(_enum(InputType, "input_type"))
    upload_bytes: Mapped[int] = mapped_column(BigInteger)
    # Image types that often have names or dates burned into the pixels (SECURITY.md section 8).
    burned_in_text_warning: Mapped[bool] = mapped_column(
        default=False, server_default=text("false")
    )
    # The file (NIfTI, or a single DICOM slice) does not record its orientation: no side or region
    # is claimed (D104, D122).
    orientation_missing: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    # A fixed code (never free text from the file) when status is failed or rejected.
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=func.now(), onupdate=utcnow
    )
    finished_at: Mapped[datetime | None]

    __table_args__ = (
        Index("ix_scans_owner_id_created_at_id", "owner_id", "created_at", "id"),  # history (M7)
        CheckConstraint("upload_bytes >= 0", name="upload_bytes_non_negative"),
        CheckConstraint(
            "(status IN ('failed', 'rejected')) = (error_code IS NOT NULL)",
            name="error_code_only_when_failed",
        ),
        CheckConstraint(
            "(status IN ('done', 'failed', 'rejected')) = (finished_at IS NOT NULL)",
            name="finished_at_only_when_finished",
        ),
    )
