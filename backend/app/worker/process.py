"""Processing one queued scan.

1. Claim it: queued -> processing, in one UPDATE, so two workers never take the same scan.
2. Decrypt the quarantine file into memory (never to disk) and hand it to the sandboxed child.
3. Store the child's clean image encrypted (kind "image"), delete the quarantine file and its key,
   and record the result. The analysis (facts card) is added in M3 commit 4.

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
from app.models import FileKind, Scan, ScanStatus, StoredFile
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


def process_scan(
    db: Session, store: FileStore, scan_id: uuid.UUID, *, sandbox: Sandbox = run_sandboxed
) -> None:
    if not claim(db, scan_id):
        return  # already taken by another worker, finished, or gone
    scan = db.get(Scan, scan_id)
    if scan is None:
        return
    quarantine = quarantine_of(db, scan_id)
    if quarantine is None:
        _fail(db, store, scan, ErrorCode.EXPIRED)
        return

    max_bytes, _ = limit_for(scan.upload_format)
    try:
        plaintext = store.read_all(quarantine, max_bytes=max_bytes)
    except (DecryptionError, FileTooLargeError, OSError):
        logger.warning("scan %s: quarantine file missing or failed its integrity check", scan_id)
        _fail(db, store, scan, ErrorCode.WORKER_FAILED)
        return

    two_d = image_format_for(scan.upload_format) is ImageFormat.PNG
    result = sandbox(
        CHILD_MODULE,
        [scan.upload_format.value],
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

    with store.create(db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.IMAGE) as writer:
        writer.write(image)
    scan.input_type = report.input_type
    scan.burned_in_text_warning = report.burned_in_text
    finish(db, store, scan, ScanStatus.DONE)
