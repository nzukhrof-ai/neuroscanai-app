"""Housekeeping, run by the worker at start-up and then every minute.

1. A scan "processing" for more than STALE_AFTER: the worker stopped while working on it. It is
   marked failed (interrupted) and its quarantine file deleted.
2. A scan still queued after QUARANTINE_MAX_AGE: the raw upload may not wait longer (D50). It is
   marked failed (expired) and its quarantine file deleted.
   A 3D study whose T2 has not arrived after STUDY_WAIT is given up the same way (study
   incomplete, D177). The T1C is in quarantine from its upload, and the hour counts from then, so
   the wait for the T2 is shorter than the hour: a completed study still has time in the queue.
   A study for which nobody chose a series within SERIES_WAIT is given up too (D227), with every
   series of its upload. Also counted from the upload, and shorter than the hour.
3. A scan queued for more than RESEND_AFTER and not in the Redis queue: its job was lost (Redis
   restart, or the push failed after the upload, D60). It is queued again.
4. Files on disk older than ORPHAN_MIN_AGE that have no database row (a crash or rollback after the
   file was written) or were never finished (".part"): deleted. They cannot be read anyway, since
   their key is gone or was never stored.
5. Reports: "processing" for more than STALE_AFTER is marked failed; queued but missing from the
   Redis queue is queued again. A waiting report holds no raw upload, so it does not expire.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.rate_limit import RedisContext, RedisUnavailableError
from app.core.time import utcnow
from app.models import ReportRecord, ReportStatus, Scan, ScanStatus, StoredFile
from app.services import job_queue
from app.services.storage import ENCRYPTED_SUFFIX, PARTIAL_SUFFIX, FileStore
from app.worker.errors import ErrorCode
from app.worker.process import finish
from app.worker.report_job import ReportError, finish_report

logger = logging.getLogger(__name__)

RESEND_AFTER = timedelta(minutes=2)
STALE_AFTER = timedelta(minutes=10)  # well above the 3-minute limit for one child process
QUARANTINE_MAX_AGE = timedelta(hours=1)
STUDY_WAIT = timedelta(minutes=30)  # for the T2 of a 3D study, counted from the T1C's upload
SERIES_WAIT = timedelta(minutes=45)  # for the choice of a series, counted from the first upload
ORPHAN_MIN_AGE = timedelta(hours=1)


@dataclass
class SweepReport:
    interrupted: int = 0
    expired: int = 0
    studies_incomplete: int = 0
    series_not_chosen: int = 0
    requeued: int = 0
    orphans_removed: int = 0
    reports_interrupted: int = 0
    reports_requeued: int = 0


def _give_up(
    db: Session,
    store: FileStore,
    scan_ids: list[uuid.UUID],
    status: ScanStatus,
    error: ErrorCode,
) -> int:
    count = 0
    for scan_id in scan_ids:
        scan = db.scalar(select(Scan).where(Scan.id == scan_id).with_for_update(skip_locked=True))
        if scan is None or scan.status is not status:
            db.rollback()
            continue
        finish(db, store, scan, ScanStatus.FAILED, error)
        count += 1
    return count


def _requeue(db: Session, redis: RedisContext, now: datetime) -> int:
    waiting = list(
        db.scalars(
            select(Scan.id).where(
                Scan.status == ScanStatus.QUEUED, Scan.created_at < now - RESEND_AFTER
            )
        )
    )
    count = 0
    key = job_queue.queue_key(redis)
    try:
        for scan_id in waiting:
            if redis.client.lpos(key, job_queue.encode_job(scan_id)) is None:
                redis.client.lpush(key, job_queue.encode_job(scan_id))
                count += 1
    except RedisError:
        logger.warning("sweep could not reach Redis; lost jobs are queued at the next sweep")
    return count


def _sweep_reports(db: Session, redis: RedisContext, now: datetime, report: SweepReport) -> None:
    stale = db.scalars(
        select(ReportRecord)
        .where(
            ReportRecord.status == ReportStatus.PROCESSING,
            ReportRecord.updated_at < now - STALE_AFTER,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for record in stale:
        finish_report(db, record, ReportError.INTERRUPTED)
        report.reports_interrupted += 1
    db.commit()
    waiting = db.scalars(
        select(ReportRecord.id).where(
            ReportRecord.status == ReportStatus.QUEUED, ReportRecord.updated_at < now - RESEND_AFTER
        )
    ).all()
    key = job_queue.report_queue_key(redis)
    try:
        for report_id in waiting:
            if redis.client.lpos(key, job_queue.encode_report_job(report_id)) is None:
                job_queue.enqueue_report(redis, report_id)
                report.reports_requeued += 1
    except (RedisError, RedisUnavailableError):
        logger.warning("sweep could not reach Redis; lost jobs are queued at the next sweep")


def _remove_orphans(db: Session, store: FileStore, now: datetime) -> int:
    if not store.root.exists():
        return 0
    cutoff = (now - ORPHAN_MIN_AGE).timestamp()
    candidates: dict[uuid.UUID, list[Path]] = {}
    removed = 0
    for path in store.root.glob("*/*"):
        if not path.is_file() or path.stat().st_mtime >= cutoff:
            continue
        if path.suffix == PARTIAL_SUFFIX:
            path.unlink(missing_ok=True)
            removed += 1
        elif path.suffix == ENCRYPTED_SUFFIX:
            try:
                candidates.setdefault(uuid.UUID(path.stem), []).append(path)
            except ValueError:
                continue  # not one of ours; left alone
    if candidates:
        known = set(db.scalars(select(StoredFile.id).where(StoredFile.id.in_(candidates))))
        for file_id, paths in candidates.items():
            if file_id not in known:
                for path in paths:
                    path.unlink(missing_ok=True)
                    removed += 1
    db.rollback()
    return removed


def sweep(
    db: Session, store: FileStore, redis: RedisContext, *, now: datetime | None = None
) -> SweepReport:
    now = now or utcnow()
    report = SweepReport()
    stale = list(
        db.scalars(
            select(Scan.id).where(
                Scan.status == ScanStatus.PROCESSING, Scan.updated_at < now - STALE_AFTER
            )
        )
    )
    report.interrupted = _give_up(db, store, stale, ScanStatus.PROCESSING, ErrorCode.INTERRUPTED)
    expired = list(
        db.scalars(
            select(Scan.id).where(
                Scan.status == ScanStatus.QUEUED, Scan.created_at < now - QUARANTINE_MAX_AGE
            )
        )
    )
    report.expired = _give_up(db, store, expired, ScanStatus.QUEUED, ErrorCode.EXPIRED)
    incomplete = list(
        db.scalars(
            select(Scan.id).where(
                Scan.status == ScanStatus.AWAITING_FILES, Scan.created_at < now - STUDY_WAIT
            )
        )
    )
    report.studies_incomplete = _give_up(
        db, store, incomplete, ScanStatus.AWAITING_FILES, ErrorCode.STUDY_INCOMPLETE
    )
    undecided = list(
        db.scalars(
            select(Scan.id).where(
                Scan.status == ScanStatus.CHOOSING_SERIES, Scan.created_at < now - SERIES_WAIT
            )
        )
    )
    report.series_not_chosen = _give_up(
        db, store, undecided, ScanStatus.CHOOSING_SERIES, ErrorCode.SERIES_NOT_CHOSEN
    )
    report.requeued = _requeue(db, redis, now)
    _sweep_reports(db, redis, now, report)
    report.orphans_removed = _remove_orphans(db, store, now)
    db.rollback()
    if report != SweepReport():
        logger.info("sweep: %s", report)
    return report
