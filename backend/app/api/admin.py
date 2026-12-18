"""/auth/admin/...: accounts and the audit log, for admins only. Under /auth, which Caddy already
sends to the API (D75); /admin is the page. The services check the role, through
app/core/permissions.py. Changes also need the admin's own password and code (D125)."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, status

from app.api.deps import ClientIpDep, CurrentSessionDep, DbDep, LimiterDep, MailerDep, SettingsDep
from app.api.owner_check import OwnerCheckDep
from app.api.two_factor import queue_emails
from app.core import permissions
from app.core.permissions import Action
from app.core.time import utcnow
from app.models import AuditLog
from app.schemas.admin import (
    AdminUserListOut,
    AdminUserOut,
    AuditEntryOut,
    AuditListOut,
    AuditPersonOut,
    ChainCheckOut,
    ChangeRoleIn,
)
from app.schemas.auth import OwnerProofIn
from app.services import admin_users, audit_view
from app.services.admin_tools import AdminToolError
from app.services.admin_users import UserNotFoundError
from app.services.audit_view import AuditPage, EventGroup
from app.services.paging import BadCursorError

router = APIRouter(prefix="/auth/admin", tags=["admin"])

BAD_CURSOR = "This page of the list is not valid. Load the list again."
USER_NOT_FOUND = "This account no longer exists."


@contextmanager
def _refusals() -> Iterator[None]:
    try:
        yield
    except AdminToolError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from None
    except UserNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=USER_NOT_FOUND) from None


@router.get("/users", response_model=AdminUserListOut, responses={403: {}})
def list_users(
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    ip: ClientIpDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    after: Annotated[str | None, Query(max_length=60)] = None,
    email: Annotated[str | None, Query(max_length=320)] = None,
) -> AdminUserListOut:
    try:
        page = admin_users.list_users(
            db, limiter, admin=current.user, ip=ip, limit=limit, after=after, email=email
        )
    except BadCursorError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=BAD_CURSOR) from None
    users = [AdminUserOut.model_validate(user) for user in page.users]
    return AdminUserListOut(users=users, total=page.total, next=page.next_cursor)


@router.post("/users/{user_id}/role", response_model=AdminUserOut, responses={403: {}, 409: {}})
def change_role(
    user_id: uuid.UUID,
    body: ChangeRoleIn,
    current: CurrentSessionDep,
    owner: OwnerCheckDep,
    background: BackgroundTasks,
    db: DbDep,
    mailer: MailerDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> AdminUserOut:
    permissions.require(current.user, Action.MANAGE_USERS)  # before any password is looked at
    admin = owner.confirm(body)
    with _refusals():
        user, emails = admin_users.change_role(
            db, admin=admin, user_id=user_id, role=body.role, ip=ip, origin=settings.cors_origin
        )
    queue_emails(background, mailer, emails)
    return AdminUserOut.model_validate(user)


@router.post(
    "/users/{user_id}/reset-2fa", response_model=AdminUserOut, responses={403: {}, 409: {}}
)
def reset_two_factor(
    user_id: uuid.UUID,
    body: OwnerProofIn,
    current: CurrentSessionDep,
    owner: OwnerCheckDep,
    background: BackgroundTasks,
    db: DbDep,
    mailer: MailerDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> AdminUserOut:
    """Turns the authenticator app off and signs the user out everywhere."""
    permissions.require(current.user, Action.MANAGE_USERS)
    admin = owner.confirm(body)
    with _refusals():
        user, emails = admin_users.reset_two_factor(
            db, admin=admin, user_id=user_id, ip=ip, origin=settings.cors_origin
        )
    queue_emails(background, mailer, emails)
    return AdminUserOut.model_validate(user)


def _entry(entry: AuditLog, page: AuditPage) -> AuditEntryOut:
    def person(user_id: uuid.UUID | None) -> AuditPersonOut | None:
        return AuditPersonOut(id=user_id, email=page.emails.get(user_id)) if user_id else None

    return AuditEntryOut(
        id=entry.id,
        time=entry.occurred_at,
        event=entry.event_type,
        actor=person(entry.actor_user_id),
        user=person(audit_view.subject_of(entry)),
        details={key: value for key, value in entry.details.items() if key != "user"},
    )


@router.get("/audit", response_model=AuditListOut, responses={403: {}})
def list_audit_entries(
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    ip: ClientIpDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    group: EventGroup | None = None,
    user: uuid.UUID | None = None,
) -> AuditListOut:
    page = audit_view.list_entries(
        db,
        limiter,
        admin=current.user,
        ip=ip,
        limit=limit,
        before=before,
        group=group,
        user_id=user,
    )
    entries = [_entry(entry, page) for entry in page.entries]
    return AuditListOut(entries=entries, next=page.next_before)


@router.post("/audit/verify", response_model=ChainCheckOut, responses={403: {}, 429: {}})
def verify_audit_log(
    current: CurrentSessionDep, db: DbDep, limiter: LimiterDep, ip: ClientIpDep
) -> ChainCheckOut:
    """Recomputes every entry's hash. Known limits (D126): it cannot notice that the newest
    entries were deleted, nor that every entry after a change was written anew."""
    check = audit_view.check_chain(db, limiter, admin=current.user, ip=ip)
    return ChainCheckOut(
        ok=check.ok,
        entries_checked=check.entries_checked,
        first_broken_id=check.first_broken_id,
        checked_at=utcnow(),
    )
