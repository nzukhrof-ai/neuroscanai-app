"""Asking for a report and reading it. One report per analysis, always the user's own."""

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.crypto import DecryptionError
from app.core.permissions import Action
from app.core.rate_limit import Limit, RateLimiter, RedisContext, RedisUnavailableError
from app.models import (
    Analysis,
    FileKind,
    ReportRecord,
    ReportStatus,
    Scan,
    ScanStatus,
    StoredFile,
    User,
)
from app.reports.contract import StoredReport
from app.reports.review import NO_REVIEW, Review
from app.schemas.patient_details import PatientDetails
from app.services import job_queue
from app.services.audit import AuditEvent, record_event
from app.services.patient_details import PatientVault, ShownIn, details_to_show
from app.services.review_store import ReviewVault, read_review
from app.services.scans import get_own_scan, latest_analysis
from app.services.storage import FileStore

logger = logging.getLogger(__name__)

REPORTS_PER_USER = Limit("report-user", 20, 60 * 60)
PDFS_PER_USER = Limit("report-pdf-user", 60, 60 * 60)
MAX_REPORT_BYTES = 1024 * 1024  # far above the largest report the contract allows


class NoResultError(Exception):
    """The scan has no finished result to write a report about."""


class ReportNotFoundError(Exception):
    """Nobody has asked for a report about this result."""


class ReportNotReadyError(Exception):
    """The report is not written yet, or writing it failed."""


@dataclass(frozen=True)
class OpenedReport:
    scan: Scan
    analysis: Analysis
    record: ReportRecord
    content: StoredReport | None  # only when the report is done
    patient: PatientDetails | None = None  # for the header; not part of the stored report (D207)
    patient_unreadable: bool = False
    review: Review = NO_REVIEW  # the clinician's edits and approval, only when done (D212)


def report_of(db: Session, analysis: Analysis | None) -> ReportRecord | None:
    if analysis is None:
        return None
    return db.scalar(select(ReportRecord).where(ReportRecord.analysis_id == analysis.id))


def file_of(db: Session, record: ReportRecord) -> StoredFile | None:
    return db.scalar(
        select(StoredFile).where(
            StoredFile.id == record.file_id,
            StoredFile.owner_id == record.owner_id,
            StoredFile.kind == FileKind.REPORT,
        )
    )


def read_content(store: FileStore, stored: StoredFile | None) -> StoredReport:
    """Raises DecryptionError, FileTooLargeError, OSError or ValueError if it is damaged."""
    if stored is None:
        raise ValueError("the report's file is missing")
    return StoredReport.model_validate_json(store.read_all(stored, max_bytes=MAX_REPORT_BYTES))


def request_report(
    db: Session,
    redis: RedisContext,
    limiter: RateLimiter,
    *,
    user: User,
    scan_id: uuid.UUID,
) -> ReportStatus:
    """Queue a report about the scan's newest result. Asking again changes nothing, unless the
    last try failed: then it is queued again."""
    permissions.require(user, Action.CREATE_REPORT)
    limiter.hit(REPORTS_PER_USER, str(user.id))
    scan = get_own_scan(db, user, scan_id, Action.CREATE_REPORT)
    analysis = latest_analysis(db, scan) if scan.status is ScanStatus.DONE else None
    if analysis is None:
        raise NoResultError
    # Two requests at once: the second waits here, then finds the first one's row.
    locked = db.scalar(select(Analysis.id).where(Analysis.id == analysis.id).with_for_update())
    if locked is None:
        raise NoResultError  # the scan was deleted while this request waited
    record = db.scalar(
        select(ReportRecord)
        .where(ReportRecord.analysis_id == analysis.id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if record is not None and record.status is not ReportStatus.FAILED:
        status = record.status
        db.rollback()
        return status
    if record is None:
        record = ReportRecord(id=uuid.uuid4(), owner_id=user.id, analysis_id=analysis.id)
        db.add(record)
    record.status = ReportStatus.QUEUED
    record.error_code = None
    record.finished_at = None
    db.flush()
    report_id = record.id
    record_event(
        db,
        AuditEvent.REPORT_REQUESTED,
        actor_user_id=user.id,
        details={"scan_id": str(scan_id), "report_id": str(report_id)},
    )
    db.commit()
    try:
        job_queue.enqueue_report(redis, report_id)
    except RedisUnavailableError:
        logger.warning("could not queue report %s; the worker sweep will pick it up", report_id)
    return ReportStatus.QUEUED


def open_own_report(
    db: Session,
    store: FileStore,
    vault: PatientVault,
    reviews: ReviewVault,
    *,
    user: User,
    scan_id: uuid.UUID,
) -> OpenedReport:
    """The report about the scan's newest result. Reading a finished one is audited; asking for
    the state of an unfinished one is not. Raises DecryptionError, OSError or ValueError if the
    stored file is damaged."""
    return _open(
        db,
        store,
        vault,
        reviews,
        user,
        scan_id,
        action=Action.VIEW_REPORT,
        event=AuditEvent.REPORT_VIEWED,
        where="report",
    )


def open_own_report_for_trail(
    db: Session, store: FileStore, reviews: ReviewVault, *, user: User, scan_id: uuid.UUID
) -> OpenedReport:
    """How a finished report was made (D211). Without the patient details: the trail shows none."""
    opened = _open(
        db,
        store,
        None,
        reviews,
        user,
        scan_id,
        action=Action.VIEW_REPORT_TRAIL,
        event=AuditEvent.REPORT_VIEWED,
        where="report",
    )
    if opened.content is None:
        raise ReportNotReadyError
    return opened


def open_own_report_for_pdf(
    db: Session,
    store: FileStore,
    vault: PatientVault,
    reviews: ReviewVault,
    limiter: RateLimiter,
    *,
    user: User,
    scan_id: uuid.UUID,
) -> OpenedReport:
    """Like open_own_report, but only a finished report, limited, and audited as a download."""
    permissions.require(user, Action.DOWNLOAD_REPORT)
    limiter.hit(PDFS_PER_USER, str(user.id))
    opened = _open(
        db,
        store,
        vault,
        reviews,
        user,
        scan_id,
        action=Action.DOWNLOAD_REPORT,
        event=AuditEvent.REPORT_DOWNLOADED,
        where="pdf",
    )
    if opened.content is None:
        raise ReportNotReadyError
    return opened


def _open(
    db: Session,
    store: FileStore,
    vault: PatientVault | None,
    reviews: ReviewVault,
    user: User,
    scan_id: uuid.UUID,
    *,
    action: Action,
    event: AuditEvent,
    where: ShownIn,
) -> OpenedReport:
    scan = get_own_scan(db, user, scan_id, action)
    analysis = latest_analysis(db, scan)
    record = report_of(db, analysis)
    if analysis is None or record is None:
        raise ReportNotFoundError
    if record.status is not ReportStatus.DONE:
        return OpenedReport(scan, analysis, record, None)
    content = read_content(store, file_of(db, record))
    review = read_review(db, reviews, user, report_id=record.id, scan_id=scan.id)
    record_event(
        db,
        event,
        actor_user_id=user.id,
        details={
            "scan_id": str(scan.id),
            "report_id": str(record.id),
            # A PDF leaves the app: whether it was marked as a draft (D246).
            **({"draft": review.approval is None} if event is AuditEvent.REPORT_DOWNLOADED else {}),
        },
    )
    patient, unreadable = None, False
    try:
        patient = details_to_show(db, vault, user, scan.id, where) if vault else None
    except DecryptionError:  # the report itself is fine, and entering them again repairs it
        logger.error("scan %s: the patient details failed their check", scan.id)
        unreadable = True
    db.commit()
    return OpenedReport(scan, analysis, record, content, patient, unreadable, review)
