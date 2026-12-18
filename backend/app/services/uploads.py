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
"""

import logging
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.file_types import SNIFF_BYTES, detect_format, is_2d_format
from app.core.permissions import Action
from app.core.rate_limit import Limit, RateLimiter, RedisContext, RedisUnavailableError
from app.models import FileKind, Scan, ScanStatus, UploadFormat, User
from app.services import job_queue
from app.services.audit import AuditEvent, record_event
from app.services.storage import FileStore

logger = logging.getLogger(__name__)

MB = 1024 * 1024
# SECURITY.md section 8. Module constants (not settings) so tests can lower them.
MAX_2D_BYTES = 20 * MB
MAX_3D_BYTES = 500 * MB
MAX_ACTIVE_SCANS_PER_USER = 2  # SECURITY.md section 10: concurrent jobs per user

UPLOADS_PER_USER = Limit("upload-user", 20, 60 * 60)
UPLOADS_PER_IP = Limit("upload-ip", 60, 60 * 60)

ACTIVE = (ScanStatus.QUEUED, ScanStatus.PROCESSING)


class Refusal(StrEnum):
    UNSUPPORTED_TYPE = "unsupported_type"
    EMPTY = "empty"
    TOO_LARGE_2D = "too_large_2d"
    TOO_LARGE_3D = "too_large_3d"
    TOO_MANY_ACTIVE = "too_many_active"
    ACCOUNT_GONE = "account_gone"  # deleted while the file was arriving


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
) -> None:
    """Everything that can refuse an upload without reading its body."""
    permissions.require(user, Action.UPLOAD_SCAN)
    limiter.hit(UPLOADS_PER_USER, str(user.id))
    limiter.hit(UPLOADS_PER_IP, ip)
    if declared_bytes is not None and declared_bytes > MAX_3D_BYTES:
        raise UploadRefusedError(Refusal.TOO_LARGE_3D)
    if _active_scans(db, user.id) >= MAX_ACTIVE_SCANS_PER_USER:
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


def receive(
    db: Session,
    store: FileStore,
    redis: RedisContext,
    *,
    user: User,
    chunks: Iterator[bytes],
    declared_bytes: int | None,
) -> Accepted:
    """Read, check and store one upload. Raises UploadRefusedError; nothing is kept then."""
    try:
        accepted = _receive(db, store, user=user, chunks=chunks, declared_bytes=declared_bytes)
    except BaseException:
        db.rollback()  # also drops a scan row flushed just before a late refusal
        raise
    try:
        job_queue.enqueue_scan(redis, accepted.scan_id)
    except RedisUnavailableError:
        # The scan is safely stored and queued in the database; the worker's sweep queues it.
        logger.warning(
            "could not queue scan %s; the worker sweep will pick it up", accepted.scan_id
        )
    return accepted


def _receive(
    db: Session,
    store: FileStore,
    *,
    user: User,
    chunks: Iterator[bytes],
    declared_bytes: int | None,
) -> Accepted:
    head = _Head(chunks)
    if not head.data:
        raise UploadRefusedError(Refusal.EMPTY)
    upload_format = detect_format(head.data[:SNIFF_BYTES])
    if upload_format is None:
        raise UploadRefusedError(Refusal.UNSUPPORTED_TYPE)
    max_bytes, too_large = limit_for(upload_format)
    if declared_bytes is not None and declared_bytes > max_bytes:
        raise UploadRefusedError(too_large)

    scan_id = uuid.uuid4()
    with store.create(db, owner_id=user.id, scan_id=scan_id, kind=FileKind.QUARANTINE) as writer:
        writer.write(head.data)
        for chunk in head.rest():
            if writer.bytes_written + len(chunk) > max_bytes:
                raise UploadRefusedError(too_large)  # the partial file is deleted on the way out
            writer.write(chunk)
        if writer.bytes_written > max_bytes:
            raise UploadRefusedError(too_large)

        # Lock the user row: a parallel upload by the same user waits here, then sees this scan.
        # Deleting the account waits for the same lock, so either it or this upload sees the other.
        locked = db.scalar(select(User.id).where(User.id == user.id).with_for_update())
        if locked is None:
            raise UploadRefusedError(Refusal.ACCOUNT_GONE)
        if _active_scans(db, user.id) >= MAX_ACTIVE_SCANS_PER_USER:
            raise UploadRefusedError(Refusal.TOO_MANY_ACTIVE)
        db.add(
            Scan(
                id=scan_id,
                owner_id=user.id,
                upload_format=upload_format,
                upload_bytes=writer.bytes_written,
                status=ScanStatus.QUEUED,
            )
        )
        db.flush()
        size = writer.bytes_written
    # Leaving the block added the quarantine file's row (with its wrapped key) to this transaction.

    record_event(
        db,
        AuditEvent.SCAN_UPLOADED,
        actor_user_id=user.id,
        details={"scan_id": str(scan_id), "format": upload_format.value, "bytes": size},
    )
    db.commit()
    return Accepted(scan_id=scan_id, upload_format=upload_format)
