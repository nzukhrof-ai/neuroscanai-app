"""Reading and deleting a user's own scans and their files. Every query filters by owner
(SECURITY.md section 5, D49)."""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.file_types import is_2d_format
from app.core.permissions import Action
from app.core.rate_limit import Limit, RateLimiter
from app.models import (
    DEFAULT_SEQUENCE,
    Analysis,
    FileKind,
    MriSequence,
    PatientDetailsRecord,
    ReportRecord,
    Scan,
    ScanStatus,
    StoredFile,
    User,
)
from app.services.audit import AuditEvent, record_event
from app.services.storage import FileStore
from app.worker.errors import ErrorCode

# Opening a result fetches two files. Each can be hundreds of MB and is decrypted here.
DOWNLOADS_PER_USER = Limit("scan-file-user", 300, 60 * 60)

PNG = "image/png"
# Also the 3D model. Not "application/gzip": the file is handed over as it is, for the page to
# unpack.
NIFTI_GZ = "application/octet-stream"


# Refusals after which the cleaned image can still be looked at.
IMAGE_KEPT = frozenset({ErrorCode.NOT_BRAIN_MRI.value, ErrorCode.SKULL_STRIPPED.value})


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


def find_file(
    db: Session, scan: Scan, kind: FileKind, sequence: MriSequence = DEFAULT_SEQUENCE
) -> StoredFile | None:
    """The mask of the current result, or the image of one sequence (a single upload has only
    the default; a 3D study also its T2, D177), or the 3D view's surfaces (D217), or a 2D image as
    the models saw it (D258)."""
    if kind is FileKind.MASK:
        return mask_of(db, scan, latest_analysis(db, scan))
    if kind in (FileKind.MESH, FileKind.CANONICAL):
        return db.scalar(
            select(StoredFile).where(
                StoredFile.scan_id == scan.id,
                StoredFile.owner_id == scan.owner_id,
                StoredFile.kind == kind,
            )
        )
    return db.scalar(
        select(StoredFile).where(
            StoredFile.scan_id == scan.id,
            StoredFile.owner_id == scan.owner_id,
            StoredFile.kind == kind,
            StoredFile.sequence == sequence,
        )
    )


def has_file(scan: Scan, kind: FileKind) -> bool:
    """A finished scan has its image (and perhaps a mask). A scan the gatekeeper could not confirm
    as a brain MRI (D156), or a skull-stripped 2D image (D188), keeps its image so the user can
    look at it, never a mask."""
    if scan.status is ScanStatus.DONE:
        return True
    return (
        kind in (FileKind.IMAGE, FileKind.CANONICAL)
        and scan.status is ScanStatus.REJECTED
        and scan.error_code in IMAGE_KEPT
    )


def open_own_file(
    db: Session,
    store: FileStore,
    limiter: RateLimiter,
    *,
    user: User,
    scan_id: uuid.UUID,
    kind: FileKind,
    sequence: MriSequence = DEFAULT_SEQUENCE,
) -> OpenedFile:
    """The cleaned image (of one sequence), the mask or the 3D view's surfaces of a finished scan,
    decrypted chunk by chunk as it is sent.

    The first chunk is read before anything is answered, so a missing or damaged file is an
    error reply (DecryptionError or OSError here). Every chunk is checked before it is sent; if
    a later one fails, the reply breaks off short of its Content-Length and the browser reports
    a failed download, never a complete one.
    """
    if kind not in (FileKind.IMAGE, FileKind.MASK, FileKind.MESH, FileKind.CANONICAL):
        raise ValueError("only files made from the cleaned image are ever served")
    permissions.require(user, Action.DOWNLOAD_SCAN_FILE)
    limiter.hit(DOWNLOADS_PER_USER, str(user.id))
    scan = get_own_scan(db, user, scan_id, Action.DOWNLOAD_SCAN_FILE)
    stored = find_file(db, scan, kind, sequence) if has_file(scan, kind) else None
    if stored is None:
        raise FileNotAvailableError

    png = kind is FileKind.CANONICAL or (
        kind is FileKind.IMAGE and is_2d_format(scan.upload_format)
    )
    size = stored.plaintext_bytes
    chunks = store.read_chunks(stored)
    first = next(chunks)

    name = kind.value if sequence is DEFAULT_SEQUENCE else f"{kind.value}_{sequence.value}"
    record_event(
        db,
        AuditEvent.SCAN_FILE_VIEWED,
        actor_user_id=user.id,
        details={"scan_id": str(scan.id), "file": name},
    )
    db.commit()  # before sending: frees the connection and the audit lock during a long download

    def content() -> Iterator[bytes]:
        yield first
        yield from chunks

    return OpenedFile(content(), size, PNG if png else NIFTI_GZ)


def delete_own_scan(db: Session, store: FileStore, *, user: User, scan_id: uuid.UUID) -> None:
    """Delete a scan with its result, report, files and keys, whatever its state. There is no undo.

    A worker busy with the scan finds it gone and drops its result. Rows are locked in the order
    everyone else takes them (result, report, scan, then the audit log), so that this never
    deadlocks with a report being asked for or written.
    """
    get_own_scan(db, user, scan_id, Action.DELETE_SCAN)
    analysis_ids = db.scalars(
        select(Analysis.id).where(Analysis.scan_id == scan_id).with_for_update()
    ).all()
    db.execute(
        select(ReportRecord.id).where(ReportRecord.analysis_id.in_(analysis_ids)).with_for_update()
    )
    scan = db.scalar(
        select(Scan).where(Scan.id == scan_id, Scan.owner_id == user.id).with_for_update()
    )
    if scan is None:  # deleted by another request while this one waited
        raise ScanNotFoundError
    file_ids = db.scalars(select(StoredFile.id).where(StoredFile.scan_id == scan_id)).all()
    had_patient_details = db.get(PatientDetailsRecord, scan_id) is not None
    db.delete(scan)  # the database deletes the rest (ON DELETE CASCADE)
    db.flush()
    if had_patient_details:
        record_event(
            db,
            AuditEvent.PATIENT_DETAILS_DELETED,
            actor_user_id=user.id,
            details={"scan_id": str(scan_id)},
        )
    record_event(
        db,
        AuditEvent.SCAN_DELETED,
        actor_user_id=user.id,
        details={"scan_id": str(scan_id), "files": len(file_ids)},
    )
    db.commit()
    store.remove_from_disk(file_ids)
