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
import time
import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.crypto import DecryptionError
from app.core.processing import Stopwatch, combined_sha256, times_text
from app.core.time import utcnow
from app.models import Analysis, FileKind, ReportRecord, ReportStatus, Scan
from app.reports.build import InvalidReportError, build_report
from app.reports.contract import StoredReport
from app.reports.interfaces import ReportChecker, ReportWriter
from app.reports.mask_source import mask_file
from app.reports.registry import CHECKERS, DEFAULT_CHECKER
from app.schemas.scans import checks_disagree, stored_card
from app.services.audit import AuditEvent, DetailValue, record_event
from app.services.storage import FileStore

logger = logging.getLogger(__name__)


# The steps the Report trail page shows while a report is made (D218).
WRITING, CHECKING = "writing", "checking"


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
    processing: dict[str, Any] | None = None,
) -> None:
    """Final state of a report. The caller holds the row lock and commits."""
    record.status = ReportStatus.FAILED if error else ReportStatus.DONE
    record.error_code = error.value if error else None
    record.file_id = file_id
    record.test_fault = test_fault
    record.finished_at = utcnow()
    record.progress_step = None
    record.processing = processing
    record_event(
        db,
        AuditEvent.REPORT_FINISHED,
        actor_user_id=record.owner_id,
        details={
            "report_id": str(record.id),
            "status": record.status.value,
            "error_code": record.error_code,
            "test_fault": test_fault,
            **_technical(processing),
        },
    )


def _technical(processing: dict[str, Any] | None) -> dict[str, DetailValue]:
    """The processing record on one line, for the audit log (D221)."""
    if processing is None:
        return {}
    out: dict[str, DetailValue] = {}
    for name in ("writer", "checker", "device", "fallback"):
        if isinstance(processing.get(name), str):
            out[name] = processing[name]
    files = processing.get("files")
    if isinstance(files, list) and files:
        out["models"] = ", ".join(str(f["model"]) for f in files)
        out["models_sha256"] = combined_sha256(files)
    out["times"] = times_text(processing.get("steps"))
    return out


def _processing(content: StoredReport, writer: ReportWriter, watch: Stopwatch) -> dict[str, Any]:
    """How a finished report was made. No text of it."""
    details = content.writer_details
    return {
        "writer": content.report.model,
        "checker": content.checker,
        "fallback": content.fallback.value if content.fallback else None,
        "prompt_fingerprint": details.prompt_fingerprint if details else None,
        "device": None,
        "files": [],
        # Only when the language model wrote it: a stand-in's report has no model to describe.
        **(writer.runtime() if details and not content.fallback else {}),
        "steps": watch.steps,
    }


def _set_step(db: Session, report_id: uuid.UUID, step: str) -> None:
    db.execute(
        update(ReportRecord)
        .where(ReportRecord.id == report_id, ReportRecord.status == ReportStatus.PROCESSING)
        .values(progress_step=step, updated_at=utcnow())
    )
    db.commit()


def _claim(db: Session, report_id: uuid.UUID) -> bool:
    claimed = db.execute(
        update(ReportRecord)
        .where(ReportRecord.id == report_id, ReportRecord.status == ReportStatus.QUEUED)
        .values(status=ReportStatus.PROCESSING, progress_step=WRITING, updated_at=utcnow())
        .returning(ReportRecord.id)
    ).first()
    db.commit()
    return claimed is not None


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

    content, error, processing = None, None, None
    watch, started = Stopwatch(), time.perf_counter()

    def checking() -> None:
        nonlocal started
        watch.add(WRITING, time.perf_counter() - started)
        started = time.perf_counter()
        _set_step(db, report_id, CHECKING)

    try:
        facts = stored_card(analysis.facts)
        if facts is None:
            raise InvalidReportError("no facts card")
        mask = mask_file(db, store, scan, analysis)
        disagree = checks_disagree(analysis) is not None  # read before the rollback
        db.rollback()  # end the read transaction; nothing is held while the report is written
        content = build_report(
            writer, checker, facts, mask, checks_disagree=disagree, on_checking=checking
        )
        watch.add(CHECKING, time.perf_counter() - started)
        processing = _processing(content, writer, watch)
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
        finish_report(
            db, record, file_id=file_id, test_fault=content.test_fault, processing=processing
        )
    db.commit()
    logger.info("report %s finished: %s", report_id, error.value if error else "done")
