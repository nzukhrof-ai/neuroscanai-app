"""The user's own profile photo: check, re-encode, encrypt, show and remove (D248).

Only its owner ever gets it: every function takes the signed-in user and nothing else says whose
photo it is. The upload is never decoded in the web process: a child without secrets does that
(app/worker/photo_child.py) and sends back a new JPEG. The original is not kept. The audit log says
that a photo was added, changed or removed, nothing about the picture.
"""

import threading

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.crypto import FieldCipher
from app.core.file_crypto import new_data_key
from app.core.file_types import SNIFF_BYTES, detect_format
from app.core.rate_limit import Limit, RateLimiter
from app.core.time import utcnow
from app.models import ProfilePhotoRecord, UploadFormat, User
from app.services.audit import AuditEvent, record_event
from app.worker.photo_child import TOO_MANY_PIXELS
from app.worker.sandbox import Outcome, run_sandboxed

MAX_PHOTO_BYTES = 5 * 1024 * 1024
CHANGES_PER_USER = Limit("profile-photo-user", 30, 60 * 60)

_FORMATS = {UploadFormat.PNG: "PNG", UploadFormat.JPEG: "JPEG"}
_JPEG_START, _MAX_CLEAN_BYTES = b"\xff\xd8\xff", 1024 * 1024
_CHILD = "app.worker.photo_child"
_SECONDS = 20.0
# Two pictures at a time are decoded beside the web process; a third waits.
_DECODING = threading.BoundedSemaphore(2)

_WRAP_LABEL = b"neuroscanai photo-key-wrap v1"
_PHOTO_LABEL = b"neuroscanai profile-photo v1"


class PhotoTypeError(Exception):
    """Not a PNG or JPEG, by its first bytes."""


class PhotoTooLargeError(Exception):
    """More bytes than allowed."""


class PhotoUnreadableError(Exception):
    """Damaged, or it took too long."""


class PhotoTooManyPixelsError(Exception):
    pass


class PhotoVault:
    """Encrypts and decrypts profile photos. Only the web process makes one."""

    def __init__(self, master_key: bytes) -> None:
        self._keys = FieldCipher(master_key, label=_WRAP_LABEL)

    def seal(self, user: User, photo: bytes) -> tuple[bytes, bytes]:
        """(wrapped data key, encrypted photo), both bound to the user"""
        data_key = new_data_key()
        sealed = FieldCipher(data_key, label=_PHOTO_LABEL).encrypt(
            photo, context=f"profile_photos.sealed:{user.id}"
        )
        return self._keys.encrypt(data_key, context=f"profile_photos.key:{user.id}"), sealed

    def open(self, record: ProfilePhotoRecord) -> bytes:
        """Raises DecryptionError."""
        owner = record.user_id
        data_key = self._keys.decrypt(record.wrapped_key, context=f"profile_photos.key:{owner}")
        return FieldCipher(data_key, label=_PHOTO_LABEL).decrypt(
            record.sealed, context=f"profile_photos.sealed:{owner}"
        )


def _record(db: Session, user: User) -> ProfilePhotoRecord | None:
    return db.scalar(select(ProfilePhotoRecord).where(ProfilePhotoRecord.user_id == user.id))


def read_photo(db: Session, vault: PhotoVault, user: User) -> bytes | None:
    record = _record(db, user)
    return vault.open(record) if record else None


def _clean(data: bytes) -> bytes:
    kind = detect_format(data[:SNIFF_BYTES])
    if kind not in _FORMATS:
        raise PhotoTypeError
    with _DECODING:
        result = run_sandboxed(
            _CHILD, [_FORMATS[kind]], data, timeout_seconds=_SECONDS, memory_bytes=None
        )
    if result.exit_code == TOO_MANY_PIXELS:
        raise PhotoTooManyPixelsError
    photo = result.stdout
    # The child's answer is not trusted either: a small JPEG, or nothing.
    if result.outcome is not Outcome.FINISHED or not photo.startswith(_JPEG_START):
        raise PhotoUnreadableError
    if len(photo) > _MAX_CLEAN_BYTES:
        raise PhotoUnreadableError
    return photo


def may_change(limiter: RateLimiter, user: User) -> None:
    """Before the body is read."""
    limiter.hit(CHANGES_PER_USER, str(user.id))


def save_photo(db: Session, vault: PhotoVault, *, user: User, data: bytes) -> None:
    if len(data) > MAX_PHOTO_BYTES:
        raise PhotoTooLargeError
    photo = _clean(data)
    # Two saves at once, or a save while the account is deleted, wait for each other here.
    db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    record = _record(db, user)
    wrapped, sealed = vault.seal(user, photo)
    if record is None:
        db.add(ProfilePhotoRecord(user_id=user.id, wrapped_key=wrapped, sealed=sealed))
    else:
        record.wrapped_key, record.sealed, record.updated_at = wrapped, sealed, utcnow()
    db.flush()
    event = AuditEvent.PHOTO_ADDED if record is None else AuditEvent.PHOTO_CHANGED
    record_event(db, event, actor_user_id=user.id)
    db.commit()
    db.refresh(user)


def remove_photo(db: Session, *, user: User) -> None:
    """Without a photo nothing happens."""
    gone = db.scalar(
        delete(ProfilePhotoRecord)
        .where(ProfilePhotoRecord.user_id == user.id)
        .returning(ProfilePhotoRecord.user_id)
    )
    if gone is not None:
        record_event(db, AuditEvent.PHOTO_REMOVED, actor_user_id=user.id)
    db.commit()
    db.refresh(user)
