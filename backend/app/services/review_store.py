"""Edits and approvals in the database: encrypting, reading, and ending an approval (D212, D213).

Apart from app/services/report_review.py, because reading a report and changing patient details
need these too. Every query filters by owner. The worker never makes a ReviewVault: nothing a
clinician writes reaches an AI step.
"""

import uuid
from datetime import datetime
from typing import Literal, TypeVar

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.crypto import DecryptionError, FieldCipher
from app.core.file_crypto import new_data_key
from app.core.permissions import Action, is_allowed
from app.core.time import utcnow
from app.models import (
    Analysis,
    PatientDetailsRecord,
    ReportApprovalRecord,
    ReportApprovalWarningRecord,
    ReportEditRecord,
    ReportRecord,
    User,
)
from app.reports.contract import SentenceStatus
from app.reports.review import (
    FIRST_WORDING,
    SECTIONS,
    WARNING_CHOICES,
    Approval,
    ApprovalWarning,
    Edit,
    EditText,
    Review,
)
from app.services.audit import AuditEvent, record_event

_WRAP_LABEL = b"neuroscanai review-key-wrap v1"
_TEXT_LABEL = b"neuroscanai review-text v1"

Because = Literal["edit", "patient_details"]
_Content = TypeVar("_Content", bound=BaseModel)


class ApprovalText(BaseModel):
    """The encrypted part of an approval."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    # Approvals from before D236 do not have it: they approved the first wording.
    wording: int = FIRST_WORDING


class ApprovalWarningText(BaseModel):
    """The encrypted part of a warning before approving."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    texts: list[str]


class ReviewVault:
    """Encrypts and decrypts what a clinician wrote; every row has its own key."""

    def __init__(self, master_key: bytes) -> None:
        self._keys = FieldCipher(master_key, label=_WRAP_LABEL)

    def seal(self, row_id: uuid.UUID, content: BaseModel) -> tuple[bytes, bytes]:
        """(wrapped data key, encrypted content), both bound to the row"""
        data_key = new_data_key()
        sealed = FieldCipher(data_key, label=_TEXT_LABEL).encrypt(
            content.model_dump_json().encode("utf-8"), context=f"review.sealed:{row_id}"
        )
        return self._keys.encrypt(data_key, context=f"review.key:{row_id}"), sealed

    def open(
        self,
        record: ReportEditRecord | ReportApprovalRecord | ReportApprovalWarningRecord,
        kind: type[_Content],
    ) -> _Content:
        """Raises DecryptionError; its text never holds anything of the content."""
        data_key = self._keys.decrypt(record.wrapped_key, context=f"review.key:{record.id}")
        plain = FieldCipher(data_key, label=_TEXT_LABEL).decrypt(
            record.sealed, context=f"review.sealed:{record.id}"
        )
        try:
            return kind.model_validate_json(plain)
        except ValueError:
            raise DecryptionError("a stored edit or approval does not fit its format") from None


def active_approval(db: Session, user: User, report_id: uuid.UUID) -> ReportApprovalRecord | None:
    return db.scalar(
        select(ReportApprovalRecord).where(
            ReportApprovalRecord.report_id == report_id,
            ReportApprovalRecord.owner_id == user.id,
            ReportApprovalRecord.removed_at.is_(None),
        )
    )


def _status(value: str | None) -> SentenceStatus | None:
    return SentenceStatus(value) if value is not None else None


def edits_of(db: Session, vault: ReviewVault, user: User, report_id: uuid.UUID) -> tuple[Edit, ...]:
    records = db.scalars(
        select(ReportEditRecord)
        .where(ReportEditRecord.report_id == report_id, ReportEditRecord.owner_id == user.id)
        .order_by(ReportEditRecord.number)
    )
    return tuple(
        Edit(
            number=r.number,
            at=r.created_at,
            section=next(s for s in SECTIONS if s == r.section),
            index=r.sentence_index,
            text=vault.open(r, EditText),
            status_before=_status(r.status_before),
            status_after=_status(r.status_after),
        )
        for r in records
    )


def approval_warnings_of(
    db: Session, vault: ReviewVault, user: User, report_id: uuid.UUID
) -> tuple[ApprovalWarning, ...]:
    records = db.scalars(
        select(ReportApprovalWarningRecord)
        .where(
            ReportApprovalWarningRecord.report_id == report_id,
            ReportApprovalWarningRecord.owner_id == user.id,
        )
        .order_by(ReportApprovalWarningRecord.shown_at)
    )
    return tuple(
        ApprovalWarning(
            at=r.shown_at,
            texts=vault.open(r, ApprovalWarningText).texts,
            kinds=r.kinds,
            choice=next((c for c in WARNING_CHOICES if c == r.choice), None),
        )
        for r in records
    )


def _patient_changed_at(db: Session, user: User, scan_id: uuid.UUID) -> datetime | None:
    return db.scalar(
        select(PatientDetailsRecord.updated_at).where(
            PatientDetailsRecord.scan_id == scan_id, PatientDetailsRecord.owner_id == user.id
        )
    )


def _last_name(db: Session, vault: ReviewVault, user: User) -> str | None:
    last = db.scalar(
        select(ReportApprovalRecord)
        .where(ReportApprovalRecord.owner_id == user.id)
        .order_by(ReportApprovalRecord.approved_at.desc())
        .limit(1)
    )
    if last is None:
        return None
    try:
        return vault.open(last, ApprovalText).name
    except DecryptionError:  # only a suggestion for an empty box
        return None


def read_review(
    db: Session, vault: ReviewVault, user: User, *, report_id: uuid.UUID, scan_id: uuid.UUID
) -> Review:
    """Raises DecryptionError when an edit or the approval is damaged: the AI's sentence must never
    be shown as if nobody had changed it."""
    edits = edits_of(db, vault, user, report_id)
    record = active_approval(db, user, report_id)
    approval = None
    if record:
        approved = vault.open(record, ApprovalText)
        approval = Approval(approved.name, record.approved_at, approved.wording)
    changed = _patient_changed_at(db, user, scan_id)
    can_review = is_allowed(user, Action.REVIEW_REPORT)
    return Review(
        # The header with the patient's name is part of what is approved, so it counts too.
        version=f"{len(edits)}.{int(changed.timestamp() * 1_000_000) if changed else 0}",
        can_review=can_review,
        edits=edits,
        approval_warnings=approval_warnings_of(db, vault, user, report_id),
        approval=approval,
        suggested_name=_last_name(db, vault, user) if can_review else None,
        editor=user.email,
    )


def end_approval(
    db: Session, user: User, *, scan_id: uuid.UUID, report_id: uuid.UUID, because: Because
) -> bool:
    """The caller holds the row lock of the scan and commits."""
    record = active_approval(db, user, report_id)
    if record is None:
        return False
    record.removed_at = utcnow()
    record.removed_because = because
    db.flush()
    record_event(
        db,
        AuditEvent.REPORT_APPROVAL_REMOVED,
        actor_user_id=user.id,
        details={"scan_id": str(scan_id), "report_id": str(report_id), "because": because},
    )
    return True


def end_approvals_of_scan(db: Session, user: User, scan_id: uuid.UUID, *, because: Because) -> None:
    report_ids = db.scalars(
        select(ReportRecord.id)
        .join(Analysis, Analysis.id == ReportRecord.analysis_id)
        .where(Analysis.scan_id == scan_id, ReportRecord.owner_id == user.id)
    ).all()
    for report_id in report_ids:
        end_approval(db, user, scan_id=scan_id, report_id=report_id, because=because)


def review_for_export(
    db: Session, vault: ReviewVault, user: User, report_id: uuid.UUID
) -> dict[str, object] | None:
    """Every edit and every approval, removed ones too; None when there are none. Raises
    DecryptionError when one is damaged."""
    edits = edits_of(db, vault, user, report_id)
    approvals = db.scalars(
        select(ReportApprovalRecord)
        .where(
            ReportApprovalRecord.report_id == report_id, ReportApprovalRecord.owner_id == user.id
        )
        .order_by(ReportApprovalRecord.approved_at)
    ).all()
    warnings = approval_warnings_of(db, vault, user, report_id)
    if not edits and not approvals:  # and so no warnings: only an edit can cause one
        return None
    return {
        "edits": [
            {
                "number": e.number,
                "at": e.at.isoformat(),
                "section": e.section,
                "sentence": e.index + 1,
                "old": e.text.old,
                "new": e.text.new,
                "status_before": e.status_before,
                "status_after": e.status_after,
                "warnings": e.text.warnings,
            }
            for e in edits
        ],
        "approvals": [
            {
                "name": vault.open(a, ApprovalText).name,
                "at": a.approved_at.isoformat(),
                "edits": a.edits,
                "removed_at": a.removed_at.isoformat() if a.removed_at else None,
                "removed_because": a.removed_because,
            }
            for a in approvals
        ],
        "warnings_before_approving": [
            {"at": w.at.isoformat(), "warnings": w.texts, "choice": w.choice} for w in warnings
        ],
    }
