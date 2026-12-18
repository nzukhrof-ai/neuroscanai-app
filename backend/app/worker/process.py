"""Processing one queued scan.

1. Claim it: queued -> processing, in one UPDATE, so two workers never take the same scan.
2. Decrypt the quarantine file into memory (never to disk) and hand it to the sandboxed child,
   which cleans it and runs the analyzer on the clean pixels.
3. Build the facts card from the analyzer's finding (app/inference/contract.py: the uncertain
   threshold, 2D, missing orientation, "no tumor" and "not a brain MRI" rules). A finding that
   breaks the contract fails the scan before anything is stored.
4. Not a brain MRI: the scan is rejected; only the facts card is kept, no image. Otherwise store
   the clean image and the mask encrypted (kinds "image" and "mask") and the facts card.
5. Delete the quarantine file and its key, and record the result, in the same transaction.

The scan row is locked when the result is written, and the result is dropped if the scan is no
longer "processing" (for example the sweep gave up on it meanwhile).
"""

import logging
import uuid
from collections.abc import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.crypto import DecryptionError
from app.core.time import utcnow
from app.inference.contract import (
    DEFAULT_UNCERTAIN_THRESHOLD,
    InvalidFindingError,
    build_facts_card,
)
from app.inference.registry import DEFAULT_ANALYZER
from app.models import Analysis, FileKind, Scan, ScanStatus, StoredFile
from app.services.audit import AuditEvent, record_event
from app.services.storage import FileStore, FileTooLargeError
from app.services.uploads import limit_for
from app.worker import limits
from app.worker.errors import ErrorCode
from app.worker.parsing.clean import ImageFormat, image_format_for
from app.worker.protocol import ProtocolError, decode
from app.worker.sandbox import Outcome, SandboxResult, run_sandboxed

logger = logging.getLogger(__name__)

CHILD_MODULE = "app.worker.child"

Sandbox = Callable[..., SandboxResult]


def quarantine_of(db: Session, scan_id: uuid.UUID) -> StoredFile | None:
    return db.scalar(
        select(StoredFile).where(
            StoredFile.scan_id == scan_id, StoredFile.kind == FileKind.QUARANTINE
        )
    )


def finish(
    db: Session,
    store: FileStore,
    scan: Scan,
    status: ScanStatus,
    error: ErrorCode | None = None,
) -> None:
    """Final state for a scan: delete its quarantine file and key, record, commit."""
    quarantine = quarantine_of(db, scan.id)
    if quarantine is not None:
        store.delete(db, quarantine)
    scan.status = status
    scan.error_code = error.value if error else None
    scan.finished_at = utcnow()
    record_event(
        db,
        AuditEvent.SCAN_FINISHED,
        actor_user_id=scan.owner_id,
        details={
            "scan_id": str(scan.id),
            "status": status.value,
            "error_code": error.value if error else None,
        },
    )
    db.commit()
    logger.info("scan %s finished: %s %s", scan.id, status.value, error.value if error else "")


def _fail(db: Session, store: FileStore, scan: Scan, error: ErrorCode) -> None:
    status = ScanStatus.REJECTED if error.is_rejection else ScanStatus.FAILED
    finish(db, store, scan, status, error)


def claim(db: Session, scan_id: uuid.UUID) -> bool:
    claimed = db.execute(
        update(Scan)
        .where(Scan.id == scan_id, Scan.status == ScanStatus.QUEUED)
        .values(status=ScanStatus.PROCESSING, updated_at=utcnow())
        .returning(Scan.id)
    ).first()
    db.commit()
    return claimed is not None


def _locked_if_processing(db: Session, scan_id: uuid.UUID) -> Scan | None:
    db.expire_all()
    scan = db.scalar(select(Scan).where(Scan.id == scan_id).with_for_update())
    return scan if scan is not None and scan.status is ScanStatus.PROCESSING else None


def _fail_if_processing(
    db: Session, store: FileStore, scan_id: uuid.UUID, error: ErrorCode
) -> None:
    """The raw file is missing, perhaps because the user has just deleted the scan. Then nothing
    is left to mark as failed."""
    scan = _locked_if_processing(db, scan_id)
    if scan is None:
        db.rollback()
        logger.info("scan %s is gone or no longer processing", scan_id)
        return
    _fail(db, store, scan, error)


def process_scan(
    db: Session,
    store: FileStore,
    scan_id: uuid.UUID,
    *,
    uncertain_threshold: float = DEFAULT_UNCERTAIN_THRESHOLD,
    analyzer: str = DEFAULT_ANALYZER,
    sandbox: Sandbox = run_sandboxed,
) -> None:
    if not claim(db, scan_id):
        return  # already taken by another worker, finished, or gone
    scan = db.get(Scan, scan_id)
    if scan is None:
        return
    quarantine = quarantine_of(db, scan_id)
    if quarantine is None:
        _fail_if_processing(db, store, scan_id, ErrorCode.EXPIRED)
        return

    max_bytes, _ = limit_for(scan.upload_format)
    try:
        plaintext = store.read_all(quarantine, max_bytes=max_bytes)
    except (DecryptionError, FileTooLargeError, OSError):
        logger.warning("scan %s: quarantine file missing or failed its integrity check", scan_id)
        _fail_if_processing(db, store, scan_id, ErrorCode.WORKER_FAILED)
        return

    two_d = image_format_for(scan.upload_format) is ImageFormat.PNG
    result = sandbox(
        CHILD_MODULE,
        [scan.upload_format.value, analyzer],
        plaintext,
        timeout_seconds=limits.TIMEOUT_2D_SECONDS if two_d else limits.TIMEOUT_3D_SECONDS,
        memory_bytes=limits.MEMORY_LIMIT_BYTES,
    )
    del plaintext
    db.rollback()  # end the read transaction; nothing is held while the child ran

    scan = _locked_if_processing(db, scan_id)
    if scan is None:
        db.rollback()
        logger.info("scan %s is no longer processing; result dropped", scan_id)
        return

    if result.outcome is Outcome.TIMEOUT:
        _fail(db, store, scan, ErrorCode.TIMEOUT)
        return
    if result.outcome is Outcome.CRASHED:
        _fail(db, store, scan, ErrorCode.WORKER_FAILED)
        return
    try:
        report, files = decode(result.stdout)
    except ProtocolError:
        _fail(db, store, scan, ErrorCode.WORKER_FAILED)
        return

    if not report.ok:
        _fail(db, store, scan, report.error_code or ErrorCode.UNREADABLE)
        return
    image = files.get("image")
    if (
        image is None
        or report.input_type is None
        or report.image_format is not image_format_for(scan.upload_format)
    ):
        _fail(db, store, scan, ErrorCode.WORKER_FAILED)
        return

    mask = files.get("mask")
    mask_id = uuid.uuid4() if mask is not None else None
    if report.finding is None or report.model_name != analyzer:
        _fail(db, store, scan, ErrorCode.ANALYSIS_FAILED)
        return
    try:
        card = build_facts_card(
            report.input_type,
            report.finding,
            mask_id=mask_id,
            uncertain_threshold=uncertain_threshold,
            orientation_missing=report.orientation_missing,
        )
    except InvalidFindingError:
        logger.warning("scan %s: the analyzer's finding broke the facts card contract", scan_id)
        _fail(db, store, scan, ErrorCode.ANALYSIS_FAILED)
        return

    scan.input_type = report.input_type
    scan.burned_in_text_warning = report.burned_in_text
    scan.orientation_missing = report.orientation_missing
    db.add(Analysis(scan_id=scan.id, facts=card.model_dump(mode="json"), model_name=analyzer))
    if not card.is_brain_mri:
        _fail(db, store, scan, ErrorCode.NOT_BRAIN_MRI)  # the card is kept, the image is not
        return

    with store.create(db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.IMAGE) as writer:
        writer.write(image)
    if mask is not None:
        with store.create(
            db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.MASK, file_id=mask_id
        ) as writer:
            writer.write(mask)
    finish(db, store, scan, ScanStatus.DONE)
