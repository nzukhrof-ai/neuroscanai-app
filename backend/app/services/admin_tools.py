"""Account changes made by the system owner from the command line (app/cli.py), or by an admin on
the admin page (app/services/admin_users.py, which allows less).

Admins are never self-registered: an existing, confirmed account
that already has the authenticator app on is promoted here.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.mailer import OutgoingEmail
from app.models import User, UserRole
from app.services import trusted_devices
from app.services.account_emails import role_changed_email
from app.services.audit import AuditEvent, record_event


class AdminToolError(ValueError):
    """The change is not allowed; the message says why, for the person at the terminal."""


@dataclass(frozen=True)
class OnAdminPage:
    """Who changed it there. On the command line nobody is signed in."""

    admin_id: uuid.UUID
    ip: str


def set_role(
    db: Session, user: User, role: UserRole, *, origin: str, by: OnAdminPage | None = None
) -> list[OutgoingEmail]:
    if user.role is role:
        raise AdminToolError(f"The account already has the role {role.value}.")
    if not user.is_email_verified:
        raise AdminToolError("The account has not confirmed its email address.")
    if role is UserRole.ADMIN and not user.has_totp:
        raise AdminToolError(
            "Admins must have two-factor authentication on. The user turns it on first "
            "(POST /auth/2fa/setup and /auth/2fa/confirm), then run this again."
        )
    previous = user.role
    user.role = role
    if role is UserRole.ADMIN:
        trusted_devices.forget_all(db, user.id)  # admins always enter the code (D252)
    record_event(
        db,
        AuditEvent.ROLE_CHANGED,
        actor_user_id=by.admin_id if by else None,
        details={
            "user": str(user.id),
            "from": previous.value,
            "to": role.value,
            **({"via": "admin_page", "ip": by.ip} if by else {"via": "command_line"}),
        },
    )
    db.commit()
    return [role_changed_email(to=user.email, origin=origin, role=role.value)]
