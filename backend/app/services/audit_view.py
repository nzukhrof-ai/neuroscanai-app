"""Reading the audit log on the admin page, and checking its chain. Nothing here can change it."""

import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.permissions import Action
from app.core.rate_limit import Limit, RateLimiter
from app.models import AuditLog, User
from app.services.admin_users import record_view
from app.services.audit import AuditEvent, ChainCheck, record_event, verify_chain

# Each check reads the whole log.
CHECKS_PER_ADMIN = Limit("audit-check", 10, 60 * 60)


class EventGroup(StrEnum):
    """The first part of an event's name."""

    AUTH = "auth"
    ACCOUNT = "account"
    SCAN = "scan"
    REPORT = "report"
    PATIENT = "patient"
    ADMIN = "admin"


_IN_GROUP = {
    group: [event.value for event in AuditEvent if event.value.startswith(f"{group.value}.")]
    for group in EventGroup
}


@dataclass(frozen=True)
class AuditPage:
    entries: list[AuditLog]
    emails: dict[uuid.UUID, str]  # of the accounts in these entries that still exist
    next_before: int | None


def subject_of(entry: AuditLog) -> uuid.UUID | None:
    """The account an administrator's action was about."""
    value = entry.details.get("user")
    try:
        return uuid.UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


def list_entries(
    db: Session,
    limiter: RateLimiter,
    *,
    admin: User,
    ip: str,
    limit: int,
    before: int | None = None,
    group: EventGroup | None = None,
    user_id: uuid.UUID | None = None,
) -> AuditPage:
    """Newest first. `user_id`: what this account did, and what administrators did to it."""
    permissions.require(admin, Action.VIEW_AUDIT_LOG)
    query = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit + 1)
    if before is not None:
        query = query.where(AuditLog.id < before)
    if group is not None:
        query = query.where(AuditLog.event_type.in_(_IN_GROUP[group]))
    if user_id is not None:
        query = query.where(
            or_(
                AuditLog.actor_user_id == user_id,
                AuditLog.details["user"].as_string() == str(user_id),
            )
        )
    entries = list(db.scalars(query))
    more = len(entries) > limit
    entries = entries[:limit]
    people = {entry.actor_user_id for entry in entries} | {subject_of(e) for e in entries}
    emails = {
        user_id: email
        for user_id, email in db.execute(
            select(User.id, User.email).where(User.id.in_(people - {None}))
        )
    }
    page = AuditPage(entries, emails, entries[-1].id if more else None)
    record_view(db, limiter, admin, AuditEvent.AUDIT_LOG_VIEWED, ip)
    return page


def check_chain(db: Session, limiter: RateLimiter, *, admin: User, ip: str) -> ChainCheck:
    permissions.require(admin, Action.VIEW_AUDIT_LOG)
    limiter.hit(CHECKS_PER_ADMIN, str(admin.id))
    check = verify_chain(db)
    record_event(
        db,
        AuditEvent.AUDIT_CHAIN_CHECKED,
        actor_user_id=admin.id,
        details={
            "ok": check.ok,
            "entries": check.entries_checked,
            "first_broken": check.first_broken_id,
            "ip": ip,
        },
    )
    db.commit()
    return check
