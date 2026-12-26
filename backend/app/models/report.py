"""A report about one analysis: its state, and which encrypted file holds its text.

The text and the sentence statuses are only in the encrypted file (kind "report", SECURITY.md
section 9). `test_fault` is also here, so that reports with a deliberate mistake by the mock writer
can be left out of any count without opening them (D109).
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, Enum, ForeignKey, String, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base


class ReportStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"


class ReportRecord(Base):
    __tablename__ = "reports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # One report per analysis. A failed one is queued again in the same row.
    analysis_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analyses.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[ReportStatus] = mapped_column(
        Enum(
            ReportStatus,
            name="report_status",
            native_enum=False,
            create_constraint=True,
            length=32,
            values_callable=lambda members: [m.value for m in members],
        ),
        default=ReportStatus.QUEUED,
    )
    file_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stored_files.id", ondelete="CASCADE")
    )
    test_fault: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    # "writing" or "checking" while it is processed (app/worker/report_job.py); null otherwise.
    progress_step: Mapped[str | None] = mapped_column(String(32))
    # How it was made: step times, model checksums, processor (D221). For the export and the audit
    # log only. Null while unfinished, for a failed report and for reports before migration 0014.
    processing: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=func.now(), onupdate=utcnow
    )
    finished_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint(
            "(status = 'failed') = (error_code IS NOT NULL)", name="error_code_only_when_failed"
        ),
        CheckConstraint("(status = 'done') = (file_id IS NOT NULL)", name="file_only_when_done"),
        CheckConstraint(
            "(status IN ('done', 'failed')) = (finished_at IS NOT NULL)",
            name="finished_at_only_when_finished",
        ),
        CheckConstraint("status = 'done' OR NOT test_fault", name="test_fault_only_when_done"),
    )
