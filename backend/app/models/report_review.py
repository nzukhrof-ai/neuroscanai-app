"""What a clinician did with a report: edits, approvals, and the warnings before approving (D212,
D213, D247).

The AI's text stays in its own file and is never changed. An edit is a row that is only ever added.
The sentences and the name on an approval are encrypted like patient details: `sealed` with a data
key of this row, `wrapped_key` that key under a key derived from MASTER_KEY. Statuses, warnings and
counts are readable, so they can be counted without opening any text.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base


class ReportEditRecord(Base):
    __tablename__ = "report_edits"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    # Who made it: only the owner of the scan can.
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int]
    section: Mapped[str] = mapped_column(String(16))
    sentence_index: Mapped[int]
    status_before: Mapped[str | None] = mapped_column(String(32))  # null: it had been removed
    status_after: Mapped[str | None] = mapped_column(String(32))  # null: removed
    warned_contradiction: Mapped[bool] = mapped_column(server_default=text("false"))
    warned_type: Mapped[bool] = mapped_column(server_default=text("false"))
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary)
    sealed: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("report_id", "number"),
        CheckConstraint("section IN ('findings', 'impression')", name="section"),
        CheckConstraint("number > 0 AND sentence_index >= 0", name="numbers"),
    )


class ReportApprovalRecord(Base):
    __tablename__ = "report_approvals"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    edits: Mapped[int]  # how many edits the approved text had
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary)
    sealed: Mapped[bytes] = mapped_column(LargeBinary)
    approved_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    removed_at: Mapped[datetime | None]
    removed_because: Mapped[str | None] = mapped_column(String(32))

    __table_args__ = (
        CheckConstraint(
            "(removed_at IS NULL) = (removed_because IS NULL)", name="removed_with_reason"
        ),
        # One approval at a time.
        Index(
            "uq_report_approvals_active",
            "report_id",
            unique=True,
            postgresql_where=text("removed_at IS NULL"),
        ),
    )


class ReportApprovalWarningRecord(Base):
    """An edit contradicted the analysis when the report was to be approved. The kinds and the
    choice can be counted; the warning itself, which quotes the result, is encrypted."""

    __tablename__ = "report_approval_warnings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reports.id", ondelete="CASCADE"), index=True
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    report_version: Mapped[str] = mapped_column(String(64))  # of the text it was about
    kinds: Mapped[str] = mapped_column(String(64))
    choice: Mapped[str | None] = mapped_column(String(16))  # null: not answered
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary)
    sealed: Mapped[bytes] = mapped_column(LargeBinary)
    shown_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    answered_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint("choice IN ('approved', 'went_back')", name="choice"),
        CheckConstraint("(choice IS NULL) = (answered_at IS NULL)", name="answered_with_time"),
    )
