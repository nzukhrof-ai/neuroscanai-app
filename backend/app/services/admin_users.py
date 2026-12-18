"""What an admin can do on the admin page (D119, D125): see the accounts, switch one between
clinician and researcher, and turn two-factor off for someone who lost their phone and codes.

Admins are made, removed and reset on the command line only, so a stolen admin session can neither
make another admin nor shut one out. Nothing here leads to anyone's scans or reports.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import ColumnElement, func, select, tuple_
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.mailer import OutgoingEmail
from app.core.permissions import Action
from app.core.rate_limit import Limit, RateLimiter
from app.models import User, UserRole
from app.services import admin_tools, two_factor
from app.services.admin_tools import AdminToolError
from app.services.audit import AuditEvent, record_event
from app.services.paging import decode_cursor, encode_cursor

# Looking is recorded too, but not every page and filter: once in this time per admin.
VIEWS_PER_ADMIN = Limit("admin-view", 1, 10 * 60)

ADMINS_ON_COMMAND_LINE = "Admin accounts are changed on the command line only."


class UserNotFoundError(Exception):
    """No such account, for example deleted meanwhile."""


@dataclass(frozen=True)
class UserPage:
    users: list[User]
    total: int  # all accounts that match, not only this page
    next_cursor: str | None


def record_view(db: Session, limiter: RateLimiter, admin: User, event: AuditEvent, ip: str) -> None:
    if limiter.allow(VIEWS_PER_ADMIN, f"{admin.id}:{event.value}"):
        record_event(db, event, actor_user_id=admin.id, details={"ip": ip})
        db.commit()


def list_users(
    db: Session,
    limiter: RateLimiter,
    *,
    admin: User,
    ip: str,
    limit: int,
    after: str | None = None,
    email: str | None = None,
) -> UserPage:
    """Newest first. `email`: any part of the address. Raises BadCursorError."""
    permissions.require(admin, Action.MANAGE_USERS)
    conditions: list[ColumnElement[bool]] = []
    if email:
        conditions.append(User.email.contains(email.strip().lower(), autoescape=True))
    total = db.scalar(select(func.count(User.id)).where(*conditions)) or 0
    query = (
        select(User)
        .where(*conditions)
        .order_by(User.created_at.desc(), User.id.desc())
        .limit(limit + 1)  # one more, to know whether there is a next page
    )
    if after is not None:
        query = query.where(tuple_(User.created_at, User.id) < tuple_(*decode_cursor(after)))
    users = list(db.scalars(query))
    more = len(users) > limit
    users = users[:limit]
    cursor = encode_cursor(users[-1].created_at, users[-1].id) if more else None
    record_view(db, limiter, admin, AuditEvent.USERS_VIEWED, ip)
    return UserPage(users, total, cursor)


def _target(db: Session, admin: User, user_id: uuid.UUID) -> User:
    """The account to change, locked. Looked at before locking: two admins who act on each other
    would otherwise wait for one another."""
    permissions.require(admin, Action.MANAGE_USERS)
    if db.scalar(select(User.role).where(User.id == user_id)) is UserRole.ADMIN:
        raise AdminToolError(ADMINS_ON_COMMAND_LINE)
    user = two_factor.lock_user(db, user_id)
    if user is None:
        raise UserNotFoundError
    if user.role is UserRole.ADMIN:  # made one at this very moment
        raise AdminToolError(ADMINS_ON_COMMAND_LINE)
    return user


def change_role(
    db: Session, *, admin: User, user_id: uuid.UUID, role: str, ip: str, origin: str
) -> tuple[User, list[OutgoingEmail]]:
    """The caller confirmed the admin. Raises AdminToolError or UserNotFoundError."""
    new_role = UserRole(role)
    if new_role is UserRole.ADMIN:  # the request model already refuses it
        raise AdminToolError(ADMINS_ON_COMMAND_LINE)
    user = _target(db, admin, user_id)
    by = admin_tools.OnAdminPage(admin.id, ip)
    return user, admin_tools.set_role(db, user, new_role, origin=origin, by=by)


def reset_two_factor(
    db: Session, *, admin: User, user_id: uuid.UUID, ip: str, origin: str
) -> tuple[User, list[OutgoingEmail]]:
    """The caller confirmed the admin. Raises AdminToolError or UserNotFoundError."""
    user = _target(db, admin, user_id)
    if not user.has_totp:
        raise AdminToolError("Two-factor authentication is not on for this account.")
    emails = two_factor.reset_by_administrator(
        db, user, origin=origin, actor_user_id=admin.id, details={"via": "admin_page", "ip": ip}
    )
    return user, emails
