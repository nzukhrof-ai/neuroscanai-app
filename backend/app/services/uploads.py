"""Receiving an upload: check type and size, encrypt into quarantine, queue the analysis.

Plain synchronous code that reads the upload from an iterator of chunks, so the web layer can
feed it from the request stream in a worker thread (app/api/scans.py) and tests can feed it
directly.

Order of work:
1. Before reading anything: may this account upload (app.core.permissions), rate limits, and at most
   MAX_ACTIVE_SCANS_PER_USER scans waiting or running.
2. Read the first bytes and find the real type (app.core.file_types). That decides the size limit.
3. Stream the rest straight into an encrypted quarantine file (D50), stopping at the limit.
   Nothing is parsed here; parsing happens in the worker.
4. In one transaction, with the user row locked so two parallel uploads cannot both slip under the
   limit: check the limit again, create the scan, keep the quarantine file, write the audit entry.
5. Queue the job. If Redis fails at this point the scan stays queued in the database, and the
   worker's sweep picks it up, so the upload is not lost.

A 3D study (D177) is two uploads: `start_study` takes the T1C and creates the scan waiting for its
files (counted as active, so it holds one of the user's slots); `add_sequence` takes the T2 and
queues the scan. `start_without_t2` queues it with the T1C alone, when the user says there is no T2
(D181): never by itself, so a T2 that got lost on the way is not mistaken for one. Only formats
that can hold a 3D volume are taken (a DICOM series as a zip, NIfTI). A 2D analysis (`receive`)
takes PNG and JPEG only (D192).
A whole examination (`start_examination`, D227) is one zip of DICOM files that holds both:
the worker lists its series and the user picks the T1C and the T2 (app/services/series.py).
Each file is checked like any upload; that they belong together is checked in the worker.
"""

import logging
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.file_types import SNIFF_BYTES, detect_format, is_2d_format
from app.core.permissions import Action
from app.core.rate_limit import Limit, RateLimiter, RedisContext, RedisUnavailableError
from app.models import (
    FileKind,
    MriSequence,
    Scan,
    ScanStatus,
    StoredFile,
    T2State,
    UploadFormat,
    User,
)
from app.services import job_queue
from app.services.audit import AuditEvent, DetailValue, record_event
from app.services.storage import FileStore

logger = logging.getLogger(__name__)

MB = 1024 * 1024
# SECURITY.md section 8. Module constants (not settings) so tests can lower them.
MAX_2D_BYTES = 20 * MB
MAX_3D_BYTES = 500 * MB
MAX_ACTIVE_SCANS_PER_USER = 2  # SECURITY.md section 10: concurrent jobs per user

UPLOADS_PER_USER = Limit("upload-user", 20, 60 * 60)
UPLOADS_PER_IP = Limit("upload-ip", 60, 60 * 60)

ACTIVE = (
    ScanStatus.AWAITING_FILES,
    ScanStatus.CHOOSING_SERIES,
    ScanStatus.QUEUED,
    ScanStatus.PROCESSING,
)

# A 2D analysis. No DICOM or NIfTI, not even one slice: not tested with the 2D models (D192).
IMAGE_FORMATS = frozenset({UploadFormat.PNG, UploadFormat.JPEG})
_NIFTI_FORMATS = frozenset({UploadFormat.NIFTI, UploadFormat.NIFTI_GZ})
# A 3D study: the T1C starts it, the T2 completes it (D177). A single DICOM file is one slice.
STUDY_FORMATS = frozenset({UploadFormat.DICOM_ZIP, UploadFormat.NIFTI, UploadFormat.NIFTI_GZ})
EXAMINATION_FORMATS = frozenset({UploadFormat.DICOM_ZIP})  # both in one upload (D227)
FIRST_SEQUENCE = MriSequence.T1C
LATER_SEQUENCES = (MriSequence.T2,)


class Refusal(StrEnum):
    UNSUPPORTED_TYPE = "unsupported_type"
    EMPTY = "empty"
    TOO_LARGE_2D = "too_large_2d"
    TOO_LARGE_3D = "too_large_3d"
    TOO_MANY_ACTIVE = "too_many_active"
    ACCOUNT_GONE = "account_gone"  # deleted while the file was arriving
    DICOM_AS_2D = "dicom_as_2d"  # one file or a zip, sent as a 2D image (D192)
    NIFTI_AS_2D = "nifti_as_2d"
    NOT_A_STUDY_FORMAT = "not_a_study_format"  # a 3D study file that cannot hold a volume
    NOT_AN_EXAMINATION = "not_an_examination"  # a whole examination that is not a zip (D227)
    NOT_WAITING = "not_waiting"  # the study is not waiting for files (queued, finished, ...)
    SEQUENCE_PRESENT = "sequence_present"  # this sequence of the study has arrived already
    NOT_A_STUDY_SEQUENCE = "not_a_study_sequence"  # not one the study takes after the T1C


class UploadRefusedError(Exception):
    def __init__(self, reason: Refusal) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True)
class Accepted:
    scan_id: uuid.UUID
    upload_format: UploadFormat


def limit_for(upload_format: UploadFormat | None) -> tuple[int, Refusal]:
    if upload_format is not None and is_2d_format(upload_format):
        return MAX_2D_BYTES, Refusal.TOO_LARGE_2D
    return MAX_3D_BYTES, Refusal.TOO_LARGE_3D


def check_before_reading(
    db: Session,
    limiter: RateLimiter,
    *,
    user: User,
    ip: str,
    declared_bytes: int | None,
    new_scan: bool = True,
) -> None:
    """Everything that can refuse an upload without reading its body. A later file of a 3D study
    (`new_scan` false) adds to a scan that already holds one of the user's slots."""
    permissions.require(user, Action.UPLOAD_SCAN)
    limiter.hit(UPLOADS_PER_USER, str(user.id))
    limiter.hit(UPLOADS_PER_IP, ip)
    if declared_bytes is not None and declared_bytes > MAX_3D_BYTES:
        raise UploadRefusedError(Refusal.TOO_LARGE_3D)
    if new_scan and _active_scans(db, user.id) >= MAX_ACTIVE_SCANS_PER_USER:
        raise UploadRefusedError(Refusal.TOO_MANY_ACTIVE)


def _active_scans(db: Session, user_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Scan)
            .where(Scan.owner_id == user_id, Scan.status.in_(ACTIVE))
        )
        or 0
    )


class _Head:
    """Collects the first SNIFF_BYTES bytes from the chunk stream, keeping the rest for later."""

    def __init__(self, chunks: Iterator[bytes]) -> None:
        self._chunks = chunks
        buffered = bytearray()
        for chunk in chunks:
            buffered += chunk
            if len(buffered) >= SNIFF_BYTES:
                break
        self.data = bytes(buffered)

    def rest(self) -> Iterator[bytes]:
        yield from self._chunks


class StudyNotFoundError(Exception):
    """No such scan for this user, reported exactly like a missing one (SECURITY.md section 5)."""


def receive(
    db: Session,
    store: FileStore,
    redis: RedisContext,
    *,
    user: User,
    chunks: Iterator[bytes],
    declared_bytes: int | None,
) -> Accepted:
    """Read, check and store one upload, and queue it. Raises UploadRefusedError; nothing is kept
    then."""

    def register(scan_id: uuid.UUID, upload_format: UploadFormat, size: int) -> None:
        _check_active(db, user)
        db.add(
            Scan(
                id=scan_id,
                owner_id=user.id,
                upload_format=upload_format,
                upload_bytes=size,
                status=ScanStatus.QUEUED,
            )
        )
        db.flush()

    accepted = _guarded(
        db,
        lambda: _receive(
            db,
            store,
            user=user,
            chunks=chunks,
            declared_bytes=declared_bytes,
            scan_id=uuid.uuid4(),
            sequence=None,
            allowed=IMAGE_FORMATS,
            register=register,
        ),
    )
    enqueue(redis, accepted.scan_id)
    return accepted


def start_study(
    db: Session,
    store: FileStore,
    *,
    user: User,
    chunks: Iterator[bytes],
    declared_bytes: int | None,
) -> Accepted:
    """The T1C of a new 3D study. The scan waits for its T2 (status awaiting_files)."""

    def register(scan_id: uuid.UUID, upload_format: UploadFormat, size: int) -> None:
        _check_active(db, user)
        db.add(
            Scan(
                id=scan_id,
                owner_id=user.id,
                upload_format=upload_format,  # the T1C's: the main image of the study
                upload_bytes=size,
                status=ScanStatus.AWAITING_FILES,
                study_3d=True,
            )
        )
        db.flush()

    return _guarded(
        db,
        lambda: _receive(
            db,
            store,
            user=user,
            chunks=chunks,
            declared_bytes=declared_bytes,
            scan_id=uuid.uuid4(),
            sequence=FIRST_SEQUENCE,
            allowed=STUDY_FORMATS,
            register=register,
        ),
    )


def start_examination(
    db: Session,
    store: FileStore,
    redis: RedisContext,
    *,
    user: User,
    chunks: Iterator[bytes],
    declared_bytes: int | None,
) -> Accepted:
    """A 3D study from one zip that holds a whole examination. Queued at once: the worker lists its
    series, and then the user chooses."""

    def register(scan_id: uuid.UUID, upload_format: UploadFormat, size: int) -> None:
        _check_active(db, user)
        db.add(
            Scan(
                id=scan_id,
                owner_id=user.id,
                upload_format=upload_format,
                upload_bytes=size,
                status=ScanStatus.QUEUED,
                study_3d=True,
            )
        )
        db.flush()

    accepted = _guarded(
        db,
        lambda: _receive(
            db,
            store,
            user=user,
            chunks=chunks,
            declared_bytes=declared_bytes,
            scan_id=uuid.uuid4(),
            sequence=None,
            allowed=EXAMINATION_FORMATS,
            register=register,
        ),
    )
    enqueue(redis, accepted.scan_id)
    return accepted


def check_sequence_wanted(
    db: Session, user: User, scan_id: uuid.UUID, sequence: MriSequence
) -> None:
    """Before reading the body: is this the user's study, waiting for this sequence?"""
    if sequence not in LATER_SEQUENCES:
        raise UploadRefusedError(Refusal.NOT_A_STUDY_SEQUENCE)
    scan = db.scalar(select(Scan).where(Scan.id == scan_id, Scan.owner_id == user.id))
    if scan is None or not scan.study_3d:
        raise StudyNotFoundError
    _check_waiting_for(db, scan, sequence)


def _check_waiting_for(db: Session, scan: Scan, sequence: MriSequence) -> None:
    if scan.status is not ScanStatus.AWAITING_FILES:
        raise UploadRefusedError(Refusal.NOT_WAITING)
    present = db.scalar(
        select(StoredFile.id).where(
            StoredFile.scan_id == scan.id,
            StoredFile.kind == FileKind.QUARANTINE,
            StoredFile.sequence == sequence,
        )
    )
    if present is not None:
        raise UploadRefusedError(Refusal.SEQUENCE_PRESENT)


def add_sequence(
    db: Session,
    store: FileStore,
    redis: RedisContext,
    *,
    user: User,
    scan_id: uuid.UUID,
    sequence: MriSequence,
    chunks: Iterator[bytes],
    declared_bytes: int | None,
) -> Accepted:
    """A later file of a 3D study (the T2). When the study is complete it is queued."""

    def register(scan_id: uuid.UUID, upload_format: UploadFormat, size: int) -> None:
        # Locked: a second upload of the same file, or a deletion, waits here and then sees this.
        scan = db.scalar(
            select(Scan).where(Scan.id == scan_id, Scan.owner_id == user.id).with_for_update()
        )
        if scan is None or not scan.study_3d:
            raise StudyNotFoundError
        _check_waiting_for(db, scan, sequence)
        scan.upload_bytes += size
        scan.status = ScanStatus.QUEUED
        db.flush()

    accepted = _guarded(
        db,
        lambda: _receive(
            db,
            store,
            user=user,
            chunks=chunks,
            declared_bytes=declared_bytes,
            scan_id=scan_id,
            sequence=sequence,
            allowed=STUDY_FORMATS,
            register=register,
        ),
    )
    enqueue(redis, accepted.scan_id)
    return accepted


def start_without_t2(
    db: Session, redis: RedisContext, *, user: User, scan_id: uuid.UUID
) -> uuid.UUID:
    """The user has no T2 for this study: queue it with the T1C alone (D181)."""
    permissions.require(user, Action.UPLOAD_SCAN)
    # Locked like a T2 that arrives: whichever comes second sees the study is not waiting.
    scan = db.scalar(
        select(Scan).where(Scan.id == scan_id, Scan.owner_id == user.id).with_for_update()
    )
    try:
        if scan is None or not scan.study_3d:
            raise StudyNotFoundError
        _check_waiting_for(db, scan, MriSequence.T2)
    except (StudyNotFoundError, UploadRefusedError):
        db.rollback()
        raise
    scan.study_t2 = T2State.MISSING
    scan.status = ScanStatus.QUEUED
    record_event(
        db,
        AuditEvent.STUDY_WITHOUT_T2,
        actor_user_id=user.id,
        details={"scan_id": str(scan_id)},
    )
    db.commit()
    enqueue(redis, scan_id)
    return scan_id


def _guarded(db: Session, work: Callable[[], Accepted]) -> Accepted:
    try:
        return work()
    except BaseException:
        db.rollback()  # also drops a scan row flushed just before a late refusal
        raise


def enqueue(redis: RedisContext, scan_id: uuid.UUID) -> None:
    try:
        job_queue.enqueue_scan(redis, scan_id)
    except RedisUnavailableError:
        # The scan is safely stored and queued in the database; the worker's sweep queues it.
        logger.warning("could not queue scan %s; the worker sweep will pick it up", scan_id)


def _check_active(db: Session, user: User) -> None:
    """With the user row locked, so two parallel uploads cannot both slip under the limit.
    Deleting the account waits for the same lock, so either it or this upload sees the other."""
    locked = db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    if locked is None:
        raise UploadRefusedError(Refusal.ACCOUNT_GONE)
    if _active_scans(db, user.id) >= MAX_ACTIVE_SCANS_PER_USER:
        raise UploadRefusedError(Refusal.TOO_MANY_ACTIVE)


def _wrong_format(upload_format: UploadFormat | None, allowed: frozenset[UploadFormat]) -> Refusal:
    if allowed is STUDY_FORMATS:
        return Refusal.NOT_A_STUDY_FORMAT
    if allowed is EXAMINATION_FORMATS:
        return Refusal.NOT_AN_EXAMINATION
    if upload_format is None:
        return Refusal.UNSUPPORTED_TYPE
    return Refusal.NIFTI_AS_2D if upload_format in _NIFTI_FORMATS else Refusal.DICOM_AS_2D


def _receive(
    db: Session,
    store: FileStore,
    *,
    user: User,
    chunks: Iterator[bytes],
    declared_bytes: int | None,
    scan_id: uuid.UUID,
    sequence: MriSequence | None,
    allowed: frozenset[UploadFormat],
    register: Callable[[uuid.UUID, UploadFormat, int], None],
) -> Accepted:
    head = _Head(chunks)
    if not head.data:
        raise UploadRefusedError(Refusal.EMPTY)
    upload_format = detect_format(head.data[:SNIFF_BYTES])
    if upload_format is None or upload_format not in allowed:
        raise UploadRefusedError(_wrong_format(upload_format, allowed))
    max_bytes, too_large = limit_for(upload_format)
    if declared_bytes is not None and declared_bytes > max_bytes:
        raise UploadRefusedError(too_large)

    with store.create(
        db,
        owner_id=user.id,
        scan_id=scan_id,
        kind=FileKind.QUARANTINE,
        sequence=sequence,
        upload_format=upload_format,
    ) as writer:
        writer.write(head.data)
        for chunk in head.rest():
            if writer.bytes_written + len(chunk) > max_bytes:
                raise UploadRefusedError(too_large)  # the partial file is deleted on the way out
            writer.write(chunk)
        if writer.bytes_written > max_bytes:
            raise UploadRefusedError(too_large)
        size = writer.bytes_written
        register(scan_id, upload_format, size)
    # Leaving the block added the quarantine file's row (with its wrapped key) to this transaction.

    details: dict[str, DetailValue] = {
        "scan_id": str(scan_id),
        "format": upload_format.value,
        "bytes": size,
    }
    if sequence is not None:
        details["sequence"] = sequence.value
    record_event(db, AuditEvent.SCAN_UPLOADED, actor_user_id=user.id, details=details)
    db.commit()
    return Accepted(scan_id=scan_id, upload_format=upload_format)
