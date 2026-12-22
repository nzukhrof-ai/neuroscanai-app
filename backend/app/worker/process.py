"""Processing one queued scan.

1. Claim it: queued -> processing, in one UPDATE, so two workers never take the same scan.
2. Decrypt the quarantine file into memory (never to disk) and hand it to the sandboxed child,
   which cleans it and runs the analyzer on the clean pixels. A 2D image comes back as an 8-bit
   picture instead, which the worker's inference process analyses with the real 2D models (D152).
3. Build the facts card from the analyzer's finding (app/inference/contract.py: the uncertain
   threshold, 2D, missing orientation, "no tumor" and "not a brain MRI" rules). A finding that
   breaks the contract fails the scan before anything is stored.
4. Store the clean image encrypted (kind "image") and the facts card, with the models' details.
   Not a brain MRI: the scan is rejected, the image is kept so the user can look at it (D156).
   Otherwise the mask too (kind "mask"), when there is one.
5. Delete the quarantine file and its key, and record the result, in the same transaction.

The scan row is locked when the result is written, and the result is dropped if the scan is no
longer "processing" (for example the sweep gave up on it meanwhile).
"""

import logging
import uuid
from collections.abc import Callable

import numpy as np
from pydantic import JsonValue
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
from app.models import Analysis, FileKind, InputType, Scan, ScanStatus, StoredFile
from app.services.audit import AuditEvent, record_event
from app.services.storage import FileStore, FileTooLargeError
from app.services.uploads import limit_for
from app.worker import limits
from app.worker.errors import ErrorCode
from app.worker.inference_client import InferenceError, TwoDAnalysis, TwoDResult
from app.worker.parsing.clean import ImageFormat, image_format_for
from app.worker.protocol import ChildReport, ProtocolError, decode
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


def _still_processing(db: Session, scan_id: uuid.UUID) -> bool:
    """A quick look without a lock; the result is written under the lock later."""
    status = db.scalar(select(Scan.status).where(Scan.id == scan_id))
    db.rollback()
    return status is ScanStatus.PROCESSING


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
    two_d: TwoDAnalysis | None = None,
    sandbox: Sandbox = run_sandboxed,
) -> None:
    """`analyzer` analyses 3D volumes in the parsing child; `two_d` analyses 2D images (the
    worker's inference process, D152). Without `two_d`, every 2D scan fails with
    `model_unavailable`: there is no fallback to a mock."""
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

    two_d_format = image_format_for(scan.upload_format) is ImageFormat.PNG
    result = sandbox(
        CHILD_MODULE,
        [scan.upload_format.value, analyzer],
        plaintext,
        timeout_seconds=limits.TIMEOUT_2D_SECONDS if two_d_format else limits.TIMEOUT_3D_SECONDS,
        memory_bytes=limits.MEMORY_LIMIT_BYTES,
    )
    del plaintext
    db.rollback()  # end the read transaction; nothing is held while the child ran

    if not _still_processing(db, scan_id):  # deleted meanwhile, for example: no need for models
        logger.info("scan %s is no longer processing; result dropped", scan_id)
        return

    # Read the child's answer and, for a 2D image, have the picture analysed, before the scan row
    # is locked: no lock is held while the models run.
    decoded: tuple[ChildReport, dict[str, bytes]] | None = None
    two_d_result: TwoDResult | None = None
    two_d_error: ErrorCode | None = None
    if result.outcome is Outcome.FINISHED:
        try:
            decoded = decode(result.stdout)
        except ProtocolError:
            decoded = None
        if decoded is not None and decoded[0].ok and decoded[0].picture_shape is not None:
            two_d_result, two_d_error = _analyze_2d(decoded[0], decoded[1], two_d)

    scan = _locked_if_processing(db, scan_id)
    if scan is None:
        db.rollback()
        logger.info("scan %s is no longer processing; result dropped", scan_id)
        return

    if result.outcome is Outcome.TIMEOUT:
        _fail(db, store, scan, ErrorCode.TIMEOUT)
        return
    if result.outcome is Outcome.CRASHED or decoded is None:
        _fail(db, store, scan, ErrorCode.WORKER_FAILED)
        return
    report, files = decoded

    if not report.ok:
        _fail(db, store, scan, report.error_code or ErrorCode.UNREADABLE)
        return
    image = files.get("image")
    if (
        image is None
        or report.input_type is None
        or report.image_format is not image_format_for(scan.upload_format)
        # A 2D image always comes back as a picture for the real models, never analysed.
        or (report.input_type is InputType.IMAGE_2D) != (report.picture_shape is not None)
    ):
        _fail(db, store, scan, ErrorCode.WORKER_FAILED)
        return

    mask = files.get("mask")
    details: dict[str, JsonValue] | None = None
    if report.picture_shape is not None:  # a 2D image, analysed by the real 2D models
        if two_d_error is not None or two_d_result is None:
            _fail(db, store, scan, two_d_error or ErrorCode.ANALYSIS_FAILED)
            return
        finding, model_name, details = (
            two_d_result.finding,
            two_d_result.model_name,
            two_d_result.details,
        )
    else:
        if report.finding is None or report.model_name != analyzer:
            _fail(db, store, scan, ErrorCode.ANALYSIS_FAILED)
            return
        finding, model_name = report.finding, analyzer
    mask_id = uuid.uuid4() if mask is not None else None
    try:
        card = build_facts_card(
            report.input_type,
            finding,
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
    db.add(
        Analysis(
            scan_id=scan.id,
            facts=card.model_dump(mode="json"),
            model_name=model_name,
            model_details=details,
        )
    )
    # The clean image is kept also when the scan is not accepted, so the user can look at what
    # the gatekeeper could not confirm (owner's decision, D156). The card says nothing more.
    with store.create(db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.IMAGE) as writer:
        writer.write(image)
    if not card.is_brain_mri:
        _fail(db, store, scan, ErrorCode.NOT_BRAIN_MRI)
        return
    if mask is not None:
        with store.create(
            db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.MASK, file_id=mask_id
        ) as writer:
            writer.write(mask)
    finish(db, store, scan, ScanStatus.DONE)


def _analyze_2d(
    report: ChildReport, files: dict[str, bytes], two_d: TwoDAnalysis | None
) -> tuple[TwoDResult | None, ErrorCode | None]:
    """The 2D picture through the real models. A malformed picture fails like a broken child."""
    picture_bytes = files.get("picture")
    if report.picture_shape is None:  # checked by the caller already
        return None, ErrorCode.WORKER_FAILED
    rows, columns = report.picture_shape
    if (
        picture_bytes is None
        or len(picture_bytes) != rows * columns
        or report.input_type is not InputType.IMAGE_2D
        or report.finding is not None
        or "mask" in files
    ):
        return None, ErrorCode.WORKER_FAILED
    if two_d is None:
        logger.error("a 2D scan arrived but this worker has no 2D models")
        return None, ErrorCode.MODEL_UNAVAILABLE
    picture = np.frombuffer(picture_bytes, dtype=np.uint8).reshape(rows, columns)
    try:
        return two_d.analyze(picture), None
    except InferenceError as exc:
        return None, exc.code
