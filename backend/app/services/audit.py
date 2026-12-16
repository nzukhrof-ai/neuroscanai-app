"""Writing to and verifying the hash-chained audit log.

entry_hash = SHA-256 of a canonical JSON of
(occurred_at, event_type, actor_user_id, details, prev_hash).
The first entry's prev_hash is 32 zero bytes.

Known limit: the chain detects changed, inserted or removed entries in the middle, but deleting
the newest entries leaves a shorter chain that is still valid. The trigger blocks DELETE for the
app's normal path; anchoring the latest hash outside the database is planned for the admin
page (M7).
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import func, select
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
    GOOGLE_LINKED = "auth.google_linked"
    ROLE_CHANGED = "admin.role_changed"
    TWO_FACTOR_RESET = "admin.2fa_reset"
    # M3: uploads and analyses. Status checks (polling) are not audited (owner's answer).
    SCAN_UPLOADED = "scan.uploaded"
    SCAN_FINISHED = "scan.finished"  # done, failed or rejected, with a fixed error code
    SCAN_FILE_VIEWED = "scan.file_viewed"  # M5: the cleaned image or the mask was sent
    SCAN_DELETED = "scan.deleted"  # M7: one scan with everything made from it
    # M6: reports.
    REPORT_REQUESTED = "report.requested"
    REPORT_FINISHED = "report.finished"  # done or failed, with a fixed error code
    REPORT_VIEWED = "report.viewed"
    REPORT_DOWNLOADED = "report.downloaded"  # the PDF, which leaves the app
    DATA_EXPORTED = "account.data_exported"  # M7: the zip with everything of one user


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


@dataclass(frozen=True)
class ChainCheck:
    ok: bool
    entries_checked: int
    first_broken_id: int | None = None


def verify_chain(db: Session) -> ChainCheck:
    """Recompute every hash in order. Reports the first entry that does not match."""
    expected_prev = GENESIS_HASH
    checked = 0
    # Streams rows in batches; "with" closes the server-side cursor even when we stop early.
    stmt = select(AuditLog).order_by(AuditLog.id).execution_options(yield_per=500)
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
