"""Writing to and verifying the hash-chained audit log.

entry_hash = SHA-256 of a canonical JSON of
(occurred_at, event_type, actor_user_id, details, prev_hash).
The first entry's prev_hash is 32 zero bytes.

Known limit: the chain detects changed, inserted or removed entries in the middle, but deleting
the newest entries leaves a shorter chain that is still valid. The trigger blocks DELETE for the
app's normal path. The hashes have no key, so someone with full rights on the database could also
change an entry and write all later ones anew. Both show against the signed copy of the newest
entry, kept outside the database (audit_head.py, D253).
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.models.audit import AuditLog

GENESIS_HASH = bytes(32)

# Any number works; it only has to be the same everywhere. Serialises writers of the chain.
_AUDIT_LOCK_KEY = 7_315_002_026

# Details must never hold secrets (SECURITY.md section 12). Keys containing these words are refused.
_FORBIDDEN_KEY_PARTS = ("password", "token", "secret", "key", "cookie", "authorization", "otp")

DetailValue = str | int | bool | None


class AuditEvent(StrEnum):
    # Event names, not secrets: the S105/B105 markers below mark the lines as reviewed.
    REGISTERED = "auth.registered"
    EMAIL_VERIFIED = "auth.email_verified"
    LOGIN_SUCCEEDED = "auth.login_succeeded"
    LOGIN_FAILED = "auth.login_failed"
    ACCOUNT_LOCKED = "auth.account_locked"
    TOKEN_REFRESHED = "auth.token_refreshed"  # noqa: S105  # nosec B105
    REFRESH_TOKEN_REUSED = "auth.refresh_token_reused"  # noqa: S105  # nosec B105
    LOGGED_OUT = "auth.logged_out"
    LOGGED_OUT_ALL = "auth.logged_out_all"
    PASSWORD_RESET_REQUESTED = "auth.password_reset_requested"  # noqa: S105  # nosec B105
    PASSWORD_RESET_COMPLETED = "auth.password_reset_completed"  # noqa: S105  # nosec B105
    # M2: authenticator app (2FA) and admin tools.
    LOGIN_CODE_REQUIRED = "auth.login_code_required"
    TWO_FACTOR_SETUP_STARTED = "auth.2fa_setup_started"
    TWO_FACTOR_ENABLED = "auth.2fa_enabled"
    TWO_FACTOR_DISABLED = "auth.2fa_disabled"
    RECOVERY_CODES_REGENERATED = "auth.recovery_codes_regenerated"
    RECOVERY_CODE_USED = "auth.recovery_code_used"
    DEVICE_REMEMBERED = "auth.device_remembered"  # D252
    DEVICES_FORGOTTEN = "auth.devices_forgotten"
    GOOGLE_LINKED = "auth.google_linked"
    ROLE_CHANGED = "admin.role_changed"
    TWO_FACTOR_RESET = "admin.2fa_reset"
    USERS_VIEWED = "admin.users_viewed"  # M7: the admin page
    AUDIT_LOG_VIEWED = "admin.audit_log_viewed"
    AUDIT_CHAIN_CHECKED = "admin.audit_chain_checked"
    # M3: uploads and analyses. Status checks (polling) are not audited (owner's answer).
    SCAN_UPLOADED = "scan.uploaded"
    STUDY_WITHOUT_T2 = "scan.study_without_t2"  # D181: the user started a 3D study without a T2
    # D227: how many series the upload held, how many were kept and how many deleted; no names.
    SERIES_CHOSEN = "scan.series_chosen"
    SCAN_FINISHED = "scan.finished"  # done, failed or rejected, with a fixed error code
    SCAN_FILE_VIEWED = "scan.file_viewed"  # M5: the cleaned image or the mask was sent
    # The 3D view's model (D217): built with the result or by `build-meshes`; why not, as a code.
    SCAN_MODEL_BUILT = "scan.model_3d_built"
    SCAN_MODEL_FAILED = "scan.model_3d_failed"
    SCAN_DELETED = "scan.deleted"  # M7: one scan with everything made from it
    # M6: reports.
    REPORT_REQUESTED = "report.requested"
    REPORT_FINISHED = "report.finished"  # done or failed, with a fixed error code
    REPORT_VIEWED = "report.viewed"
    REPORT_DOWNLOADED = "report.downloaded"  # the PDF, which leaves the app
    # Edits and approvals (D212, D213): ids and counts only, never a sentence or a name.
    REPORT_EDITED = "report.edited"
    REPORT_APPROVED = "report.approved"
    REPORT_APPROVAL_REMOVED = "report.approval_removed"
    # An edit contradicts the analysis (D247): the kind of warning and the choice, no words of it.
    REPORT_APPROVAL_WARNING = "report.approval_warning"
    # Patient details (D207): the names of the fields at most, never their values.
    PATIENT_DETAILS_ADDED = "patient.details_added"
    PATIENT_DETAILS_VIEWED = "patient.details_viewed"
    PATIENT_DETAILS_CHANGED = "patient.details_changed"
    PATIENT_DETAILS_DELETED = "patient.details_deleted"
    PHOTO_ADDED = "account.photo_added"  # D248: nothing about the picture
    PHOTO_CHANGED = "account.photo_changed"
    PHOTO_REMOVED = "account.photo_removed"
    NAME_CHANGED = "account.name_changed"  # D231: that it changed, never the name
    DATA_EXPORTED = "account.data_exported"  # M7: the zip with everything of one user
    ACCOUNT_DELETED = "account.deleted"  # M7: by its owner; the entries about it stay


# What "your security log" means in the export of one's data (D123): signing in, password and
# two-factor changes. Not the entries about scans and reports.
OWN_SECURITY_EVENTS = frozenset(
    event
    for event in AuditEvent
    if event.value.startswith("auth.") or event is AuditEvent.DATA_EXPORTED
)
# Done to the account by an administrator, who is the actor; the account is in details["user"].
ADMIN_EVENTS_ABOUT_A_USER = frozenset({AuditEvent.ROLE_CHANGED, AuditEvent.TWO_FACTOR_RESET})
# Failed attempts on the account (owner's decision, D127): the entry goes into the export, its IP
# address does not, because it may be somebody else's. A reused refresh token counts: it is the
# sign of a stolen session.
FAILED_ATTEMPT_EVENTS = frozenset(
    {AuditEvent.LOGIN_FAILED, AuditEvent.ACCOUNT_LOCKED, AuditEvent.REFRESH_TOKEN_REUSED}
)


class AuditDetailsError(ValueError):
    """Raised when audit details could contain a secret or a value that does not hash stably."""


def _check_details(details: dict[str, DetailValue]) -> None:
    for key, value in details.items():
        lowered = key.lower()
        if any(part in lowered for part in _FORBIDDEN_KEY_PARTS):
            raise AuditDetailsError(f"audit detail key {key!r} looks like it could hold a secret")
        # Flat values only: they round-trip through JSONB unchanged, so the hash stays stable.
        if not (value is None or isinstance(value, str | int | bool)):
            raise AuditDetailsError(f"audit detail {key!r} must be str, int, bool or None")


def compute_entry_hash(
    *,
    occurred_at: datetime,
    event_type: str,
    actor_user_id: uuid.UUID | None,
    details: dict[str, DetailValue],
    prev_hash: bytes,
) -> bytes:
    canonical = {
        "occurred_at": occurred_at.astimezone(UTC).isoformat(timespec="microseconds"),
        "event_type": event_type,
        "actor_user_id": str(actor_user_id) if actor_user_id else None,
        "details": details,
        "prev_hash": prev_hash.hex(),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("ascii")).digest()


def record_event(
    db: Session,
    event: AuditEvent,
    *,
    actor_user_id: uuid.UUID | None = None,
    details: dict[str, DetailValue] | None = None,
) -> AuditLog:
    """Append one entry. Runs inside the caller's transaction; the caller commits."""
    clean = dict(details or {})
    _check_details(clean)

    # Transaction-level lock: two requests can never chain onto the same previous entry.
    db.execute(select(func.pg_advisory_xact_lock(_AUDIT_LOCK_KEY)))
    prev_hash = (
        db.scalar(select(AuditLog.entry_hash).order_by(AuditLog.id.desc()).limit(1)) or GENESIS_HASH
    )

    occurred_at = utcnow()
    entry = AuditLog(
        occurred_at=occurred_at,
        event_type=event.value,
        actor_user_id=actor_user_id,
        details=clean,
        prev_hash=prev_hash,
        entry_hash=compute_entry_hash(
            occurred_at=occurred_at,
            event_type=event.value,
            actor_user_id=actor_user_id,
            details=clean,
            prev_hash=prev_hash,
        ),
    )
    db.add(entry)
    db.flush()
    return entry


def own_security_log(db: Session, user_id: uuid.UUID) -> list[dict[str, Any]]:
    """The user's own entries, oldest first, ready for their export. Nothing about anyone else: an
    entry made by an administrator says only that it was one."""
    by_admin = AuditLog.event_type.in_([event.value for event in ADMIN_EVENTS_ABOUT_A_USER])
    rows = db.scalars(
        select(AuditLog)
        .where(
            or_(
                and_(
                    AuditLog.actor_user_id == user_id,
                    AuditLog.event_type.in_([event.value for event in OWN_SECURITY_EVENTS]),
                ),
                and_(by_admin, AuditLog.details["user"].as_string() == str(user_id)),
            )
        )
        .order_by(AuditLog.id)
    )
    entries: list[dict[str, Any]] = []
    for row in rows:
        details = dict(row.details)
        if row.event_type in ADMIN_EVENTS_ABOUT_A_USER:
            # A fixed choice of fields: whatever is added to these entries later stays out.
            details = {
                "by": "administrator",
                **{key: details[key] for key in ("from", "to") if key in details},
            }
        elif row.event_type in FAILED_ATTEMPT_EVENTS:
            details.pop("ip", None)
        entries.append(
            {"time": row.occurred_at.isoformat(), "event": row.event_type, "details": details}
        )
    return entries


@dataclass(frozen=True)
class ChainCheck:
    ok: bool
    entries_checked: int
    first_broken_id: int | None = None


def verify_chain(db: Session, *, after: tuple[int, bytes] | None = None) -> ChainCheck:
    """Recompute every hash in order. Reports the first entry that does not match.
    `after`: only the entries that follow this one (its id and hash)."""
    after_id, expected_prev = after or (0, GENESIS_HASH)
    checked = 0
    # Streams rows in batches; "with" closes the server-side cursor even when we stop early.
    stmt = select(AuditLog).order_by(AuditLog.id).execution_options(yield_per=500)
    if after is not None:
        stmt = stmt.where(AuditLog.id > after_id)
    with db.execute(stmt).scalars() as rows:
        for row in rows:
            recomputed = compute_entry_hash(
                occurred_at=row.occurred_at,
                event_type=row.event_type,
                actor_user_id=row.actor_user_id,
                details=row.details,
                prev_hash=row.prev_hash,
            )
            if row.prev_hash != expected_prev or row.entry_hash != recomputed:
                return ChainCheck(ok=False, entries_checked=checked, first_broken_id=row.id)
            expected_prev = row.entry_hash
            checked += 1
    return ChainCheck(ok=True, entries_checked=checked)
