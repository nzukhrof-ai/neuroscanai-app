"""Reading a user's own scans and their files. Every query filters by owner (SECURITY.md
section 5, D49)."""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.file_types import is_2d_format
from app.core.permissions import Action
from app.core.rate_limit import Limit, RateLimiter
from app.models import DEFAULT_SEQUENCE, Analysis, FileKind, Scan, ScanStatus, StoredFile, User
from app.services.audit import AuditEvent, record_event
from app.services.storage import FileStore

# Opening a result fetches two files. Each can be hundreds of MB and is decrypted here.
DOWNLOADS_PER_USER = Limit("scan-file-user", 300, 60 * 60)

PNG = "image/png"
# Not "application/gzip": the file is handed over as it is, for the page to unpack.
NIFTI_GZ = "application/octet-stream"


class ScanNotFoundError(Exception):
    """No such scan for this user. Another user's scan is reported exactly like a missing one."""


class FileNotAvailableError(Exception):
    """The user's own scan has no such file: not finished, rejected, or no tumor (no mask)."""


@dataclass(frozen=True)
class OpenedFile:
    chunks: Iterator[bytes]
    size: int
    media_type: str


def get_own_scan(db: Session, user: User, scan_id: uuid.UUID, action: Action) -> Scan:
    permissions.require(user, action)
    scan = db.scalar(select(Scan).where(Scan.id == scan_id, Scan.owner_id == user.id))
    if scan is None:
        raise ScanNotFoundError
    return scan


def latest_analysis(db: Session, scan: Scan) -> Analysis | None:
    return db.scalar(
        select(Analysis)
        .where(Analysis.scan_id == scan.id)
        .order_by(Analysis.created_at.desc())
        .limit(1)
    )


def _mask_id(analysis: Analysis | None) -> uuid.UUID | None:
    """The stored file named by the facts card ("masks/<id>.nii.gz", D72)."""
    reference = analysis.facts.get("mask_file") if analysis is not None else None
    if not isinstance(reference, str):
        return None
    return uuid.UUID(reference.removeprefix("masks/").removesuffix(".nii.gz"))


def mask_of(db: Session, scan: Scan, analysis: Analysis | None) -> StoredFile | None:
    """The mask that belongs to this result, also if the scan is analysed again later."""
    mask_id = _mask_id(analysis)
    if mask_id is None:
        return None
    return db.scalar(
        select(StoredFile).where(
            StoredFile.id == mask_id,
            StoredFile.scan_id == scan.id,
            StoredFile.owner_id == scan.owner_id,
            StoredFile.kind == FileKind.MASK,
        )
    )


def _find_file(db: Session, scan: Scan, kind: FileKind) -> StoredFile | None:
    if kind is FileKind.MASK:
        return mask_of(db, scan, latest_analysis(db, scan))
    return db.scalar(
        select(StoredFile).where(
            StoredFile.scan_id == scan.id,
            StoredFile.owner_id == scan.owner_id,
            StoredFile.kind == kind,
            StoredFile.sequence == DEFAULT_SEQUENCE,
        )
    )


def open_own_file(
    db: Session,
    store: FileStore,
    limiter: RateLimiter,
    *,
    user: User,
    scan_id: uuid.UUID,
    kind: FileKind,
) -> OpenedFile:
    """The cleaned image or the mask of a finished scan, decrypted chunk by chunk as it is sent.

    The first chunk is read before anything is answered, so a missing or damaged file is an
    error reply (DecryptionError or OSError here). Every chunk is checked before it is sent; if
    a later one fails, the reply breaks off short of its Content-Length and the browser reports
    a failed download, never a complete one.
    """
    if kind not in (FileKind.IMAGE, FileKind.MASK):
        raise ValueError("only the cleaned image and the mask are ever served")
    permissions.require(user, Action.DOWNLOAD_SCAN_FILE)
    limiter.hit(DOWNLOADS_PER_USER, str(user.id))
    scan = get_own_scan(db, user, scan_id, Action.DOWNLOAD_SCAN_FILE)
    stored = _find_file(db, scan, kind) if scan.status is ScanStatus.DONE else None
    if stored is None:
        raise FileNotAvailableError

    png = kind is FileKind.IMAGE and is_2d_format(scan.upload_format)
    size = stored.plaintext_bytes
    chunks = store.read_chunks(stored)
    first = next(chunks)

    record_event(
        db,
        AuditEvent.SCAN_FILE_VIEWED,
        actor_user_id=user.id,
        details={"scan_id": str(scan.id), "file": kind.value},
    )
    db.commit()  # before sending: frees the connection and the audit lock during a long download

    def content() -> Iterator[bytes]:
        yield first
        yield from chunks

    return OpenedFile(content(), size, PNG if png else NIFTI_GZ)
