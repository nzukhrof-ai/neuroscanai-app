"""Patient details: encrypting, saving, reading and deleting them (D207 to D209).

Encrypted like the scans (envelope encryption, app.core.file_crypto): a random data key for each
value, wrapped by a key derived from MASTER_KEY, both bound to the scan, so a value copied to
another row does not open. Every save makes a new key.

Every query filters by owner. The audit log gets the names of fields, never what is in them. The
worker has no PatientVault and never calls this module.
"""

import logging
import uuid
from collections.abc import Collection, Sequence
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.crypto import DecryptionError, FieldCipher
from app.core.file_crypto import new_data_key
from app.core.permissions import Action
from app.core.rate_limit import Limit, RateLimiter
from app.models import PatientDetailsRecord, Scan, User
from app.schemas.patient_details import PatientDetails
from app.services.audit import AuditEvent, record_event
from app.services.review_store import end_approvals_of_scan
from app.services.scans import ScanNotFoundError, get_own_scan

logger = logging.getLogger(__name__)

CHANGES_PER_USER = Limit("patient-details-user", 120, 60 * 60)

_WRAP_LABEL = b"neuroscanai patient-key-wrap v1"
_DETAILS_LABEL = b"neuroscanai patient-details v1"

ShownIn = Literal["report", "pdf", "history", "dashboard", "form", "export"]


class PatientVault:
    """Encrypts and decrypts patient details. Only the web process makes one."""

    def __init__(self, master_key: bytes) -> None:
        self._keys = FieldCipher(master_key, label=_WRAP_LABEL)

    def seal(self, scan_id: uuid.UUID, details: PatientDetails) -> tuple[bytes, bytes]:
        """(wrapped data key, encrypted details)"""
        data_key = new_data_key()
        sealed = FieldCipher(data_key, label=_DETAILS_LABEL).encrypt(
            details.model_dump_json(exclude_none=True).encode("utf-8"),
            context=f"patient_details.sealed:{scan_id}",
        )
        return self._keys.encrypt(data_key, context=f"patient_details.key:{scan_id}"), sealed

    def open(self, record: PatientDetailsRecord) -> PatientDetails:
        """Raises DecryptionError; its text never holds anything of the details."""
        scan_id = record.scan_id
        data_key = self._keys.decrypt(record.wrapped_key, context=f"patient_details.key:{scan_id}")
        plain = FieldCipher(data_key, label=_DETAILS_LABEL).decrypt(
            record.sealed, context=f"patient_details.sealed:{scan_id}"
        )
        try:
            return PatientDetails.model_validate_json(plain)
        except ValueError:  # its message would hold the values
            raise DecryptionError("stored patient details do not fit their format") from None


def _record(db: Session, user: User, scan_id: uuid.UUID) -> PatientDetailsRecord | None:
    return db.scalar(
        select(PatientDetailsRecord).where(
            PatientDetailsRecord.scan_id == scan_id, PatientDetailsRecord.owner_id == user.id
        )
    )


def _viewed(db: Session, user: User, where: ShownIn, **details: str | int) -> None:
    record_event(
        db,
        AuditEvent.PATIENT_DETAILS_VIEWED,
        actor_user_id=user.id,
        details={"shown_in": where, **details},
    )


def details_to_show(
    db: Session, vault: PatientVault, user: User, scan_id: uuid.UUID, where: ShownIn
) -> PatientDetails | None:
    """For one of the user's own scans, already looked up. Audited; the caller commits. None when
    there are none."""
    record = _record(db, user, scan_id)
    if record is None:
        return None
    details = vault.open(record)
    _viewed(db, user, where, scan_id=str(scan_id))
    return details


def identifies_patient(db: Session, vault: PatientVault, user: User, scan_id: uuid.UUID) -> bool:
    """Whether a report about this scan may be approved: name and patient ID are there (D224).
    Damaged details do not count. Nothing is shown, so nothing is audited."""
    record = _record(db, user, scan_id)
    if record is None:
        return False
    try:
        return vault.open(record).identifies_patient()
    except DecryptionError:
        logger.error("scan %s: the patient details failed their check", scan_id)
        return False


def patient_ids(
    db: Session, vault: PatientVault, user: User, scan_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """For the History list: only the patient ID (D208), of the user's own scans. One audit entry
    for the whole page of the list, when it shows any. Commits."""
    records = db.scalars(
        select(PatientDetailsRecord).where(
            PatientDetailsRecord.owner_id == user.id, PatientDetailsRecord.scan_id.in_(scan_ids)
        )
    )
    found: dict[uuid.UUID, str] = {}
    for record in records:
        try:
            details = vault.open(record)
        except DecryptionError:  # one damaged entry must not hide the whole list
            logger.error("scan %s: the patient details failed their check", record.scan_id)
            continue
        if details.patient_id is not None:
            found[record.scan_id] = details.patient_id
    if found:
        _viewed(db, user, "history", scans=len(found))
        db.commit()
    return found


def for_dashboard(
    db: Session,
    vault: PatientVault,
    user: User,
    scan_ids: Collection[uuid.UUID],
    *,
    latest: uuid.UUID | None,
) -> dict[uuid.UUID, PatientDetails | None]:
    """For the dashboard (D231), of the user's own scans; None for damaged details. The caller
    passes on only what the page shows: name and ID, and of the latest 3D scan also the referring
    doctor (D232). One audit entry for the whole page, when it shows any.
    Commits."""
    records = db.scalars(
        select(PatientDetailsRecord).where(
            PatientDetailsRecord.owner_id == user.id, PatientDetailsRecord.scan_id.in_(scan_ids)
        )
    )
    found: dict[uuid.UUID, PatientDetails | None] = {}
    for record in records:
        try:
            found[record.scan_id] = vault.open(record)
        except DecryptionError:  # one damaged entry must not hide the whole page
            logger.error("scan %s: the patient details failed their check", record.scan_id)
            found[record.scan_id] = None
    shown = sum(
        1
        for scan_id, d in found.items()
        if d and (d.name or d.patient_id or (scan_id == latest and d.referring_doctor))
    )
    if shown:
        _viewed(db, user, "dashboard", scans=shown)
        db.commit()
    return found


def read_own(db: Session, vault: PatientVault, *, user: User, scan_id: uuid.UUID) -> PatientDetails:
    """For the form that changes them; empty when there are none."""
    get_own_scan(db, user, scan_id, Action.VIEW_PATIENT_DETAILS)
    details = details_to_show(db, vault, user, scan_id, "form")
    db.commit()
    return details or PatientDetails()


def _locked_scan(db: Session, user: User, scan_id: uuid.UUID) -> None:
    """Two saves at once, or a save and a deletion of the scan, wait for each other here."""
    scan = db.scalar(
        select(Scan.id).where(Scan.id == scan_id, Scan.owner_id == user.id).with_for_update()
    )
    if scan is None:
        raise ScanNotFoundError


def save_own(
    db: Session,
    vault: PatientVault,
    limiter: RateLimiter,
    *,
    user: User,
    scan_id: uuid.UUID,
    details: PatientDetails,
) -> PatientDetails:
    """Replaces everything stored for this scan. All fields empty: nothing is kept."""
    permissions.require(user, Action.CHANGE_PATIENT_DETAILS)
    limiter.hit(CHANGES_PER_USER, str(user.id))
    _locked_scan(db, user, scan_id)
    record = _record(db, user, scan_id)
    if not details.filled():
        _delete(db, user, record)
        db.commit()
        return details
    if record is None:
        event, fields = AuditEvent.PATIENT_DETAILS_ADDED, details.filled()
        wrapped, sealed = vault.seal(scan_id, details)
        db.add(
            PatientDetailsRecord(
                scan_id=scan_id, owner_id=user.id, wrapped_key=wrapped, sealed=sealed
            )
        )
    else:
        event = AuditEvent.PATIENT_DETAILS_CHANGED
        try:
            fields = details.changed_from(vault.open(record))
        except DecryptionError:  # damaged: saving again repairs it
            fields = details.filled()
        if fields:
            record.wrapped_key, record.sealed = vault.seal(scan_id, details)
    if fields:
        record_event(
            db,
            event,
            actor_user_id=user.id,
            details={"scan_id": str(scan_id), "fields": ", ".join(fields)},
        )
        # They are printed on the approved report, so it has to be approved again (D213).
        end_approvals_of_scan(db, user, scan_id, because="patient_details")
    db.commit()
    return details


def _delete(db: Session, user: User, record: PatientDetailsRecord | None) -> None:
    if record is None:
        return
    scan_id = record.scan_id
    db.delete(record)
    db.flush()
    record_event(
        db,
        AuditEvent.PATIENT_DETAILS_DELETED,
        actor_user_id=user.id,
        details={"scan_id": str(scan_id)},
    )
    end_approvals_of_scan(db, user, scan_id, because="patient_details")


def delete_own(db: Session, limiter: RateLimiter, *, user: User, scan_id: uuid.UUID) -> None:
    """The scan and its report stay. Deleting again changes nothing."""
    permissions.require(user, Action.CHANGE_PATIENT_DETAILS)
    limiter.hit(CHANGES_PER_USER, str(user.id))
    _locked_scan(db, user, scan_id)
    _delete(db, user, _record(db, user, scan_id))
    db.commit()
