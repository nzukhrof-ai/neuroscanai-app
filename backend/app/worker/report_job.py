"""Writing one queued report.

1. Claim it: queued -> processing, in one UPDATE, so two workers never write the same report.
2. The writer gets the facts card only; the checker also gets the mask (app/reports/build.py). No
   database transaction is open meanwhile: the real writer (Phase 3) will be slow.
3. Store the report with its checks as one encrypted file, and record the result, in one
   transaction. If the report is no longer "processing" (the sweep gave up on it), drop it.

Whatever goes wrong, nothing of the report is kept and the user may ask again. Report text is never
logged.
"""

import logging
import uuid
from enum import StrEnum

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.crypto import DecryptionError
from app.core.time import utcnow
from app.inference.registry import REAL_3D_ANALYZER
from app.models import Analysis, FileKind, ReportRecord, ReportStatus, Scan
from app.reports.build import InvalidReportError, build_report
from app.reports.interfaces import MaskFile, ReportChecker, ReportWriter
from app.reports.registry import CHECKERS, DEFAULT_CHECKER
from app.schemas.scans import checks_disagree, stored_card, t2_warning
from app.services.audit import AuditEvent, record_event
from app.services.scans import mask_of
from app.services.storage import FileStore
from app.services.uploads import MAX_3D_BYTES

logger = logging.getLogger(__name__)


class ReportError(StrEnum):
    """Fixed codes; the texts are in app/schemas/reports.py."""

    WRITING_FAILED = "writing_failed"
    INVALID_REPORT = "invalid_report"  # the writer or the checker broke the report rules
    INTERRUPTED = "interrupted"


def finish_report(
    db: Session,
    record: ReportRecord,
    error: ReportError | None = None,
    *,
    file_id: uuid.UUID | None = None,
    test_fault: bool = False,
) -> None:
    """Final state of a report. The caller holds the row lock and commits."""
    record.status = ReportStatus.FAILED if error else ReportStatus.DONE
    record.error_code = error.value if error else None
    record.file_id = file_id
    record.test_fault = test_fault
    record.finished_at = utcnow()
    record_event(
        db,
        AuditEvent.REPORT_FINISHED,
        actor_user_id=record.owner_id,
        details={
            "report_id": str(record.id),
            "status": record.status.value,
            "error_code": record.error_code,
            "test_fault": test_fault,
        },
    )


def _claim(db: Session, report_id: uuid.UUID) -> bool:
    claimed = db.execute(
        update(ReportRecord)
        .where(ReportRecord.id == report_id, ReportRecord.status == ReportStatus.QUEUED)
        .values(status=ReportStatus.PROCESSING, updated_at=utcnow())
        .returning(ReportRecord.id)
    ).first()
    db.commit()
    return claimed is not None


def _mask_file(db: Session, store: FileStore, scan: Scan, analysis: Analysis) -> MaskFile | None:
    stored = mask_of(db, scan, analysis)
    if stored is None:
        if analysis.facts.get("mask_file") is not None:
            raise InvalidReportError("the result names a mask that is not stored")
        return None
    db.expunge(stored)  # read() is called after the transaction has ended
    return MaskFile(
        path=store.path_for(stored.id),
        read=lambda: store.read_all(stored, max_bytes=MAX_3D_BYTES),
        # The real 3D models store tumor core (1) and edema (2); older masks are 0 and 1 (D178).
        labels="dataset501" if analysis.model_name == REAL_3D_ANALYZER else "binary",
        t2_unusable=t2_warning(scan) is not None,
    )


def process_report(
    db: Session,
    store: FileStore,
    report_id: uuid.UUID,
    *,
    writer: ReportWriter,
    checker: ReportChecker | None = None,
) -> None:
    if not _claim(db, report_id):
        return  # already taken by another worker, finished, or gone
    checker = checker or CHECKERS[DEFAULT_CHECKER]()
    row = db.execute(
        select(Analysis, Scan)
        .join(Scan, Scan.id == Analysis.scan_id)
        .join(ReportRecord, ReportRecord.analysis_id == Analysis.id)
        .where(ReportRecord.id == report_id)
    ).one_or_none()
    if row is None:
        return  # deleted meanwhile
    analysis, scan = row
    scan_id = scan.id

    content, error = None, None
    try:
        facts = stored_card(analysis.facts)
        if facts is None:
            raise InvalidReportError("no facts card")
        mask = _mask_file(db, store, scan, analysis)
        disagree = checks_disagree(analysis) is not None  # read before the rollback
        db.rollback()  # end the read transaction; nothing is held while the report is written
        content = build_report(writer, checker, facts, mask, checks_disagree=disagree)
    except (InvalidReportError, DecryptionError, ValueError) as exc:
        # Only the kind of error: a message could hold report text.
        logger.warning("report %s refused: %s", report_id, type(exc).__name__)
        error = ReportError.INVALID_REPORT
    except Exception as exc:
        logger.error("report %s could not be written: %s", report_id, type(exc).__name__)
        error = ReportError.WRITING_FAILED
    db.rollback()

    db.expire_all()
    record = db.scalar(select(ReportRecord).where(ReportRecord.id == report_id).with_for_update())
    if record is None or record.status is not ReportStatus.PROCESSING:
        db.rollback()
        logger.info("report %s is no longer processing; result dropped", report_id)
        return
    if content is None:
        finish_report(db, record, error)
    else:
        file_id = uuid.uuid4()
        with store.create(
            db, owner_id=record.owner_id, scan_id=scan_id, kind=FileKind.REPORT, file_id=file_id
        ) as out:
            out.write(content.model_dump_json().encode("utf-8"))
        finish_report(db, record, file_id=file_id, test_fault=content.test_fault)
    db.commit()
    logger.info("report %s finished: %s", report_id, error.value if error else "done")
