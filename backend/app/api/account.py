"""/auth/me/...: the user's own account as a whole. Under /auth, which Caddy already sends to the
API (D75)."""

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response, status
from fastapi.responses import StreamingResponse

from app.api.cookies import clear_session_cookies
from app.api.deps import (
    ClientIpDep,
    CurrentSessionDep,
    DbDep,
    FileStoreDep,
    LimiterDep,
    MailerDep,
    PatientVaultDep,
    ReviewVaultDep,
)
from app.api.owner_check import OwnerCheckDep
from app.api.quiet import quiet_route
from app.core import permissions
from app.core.mailer import send_quietly
from app.core.permissions import Action
from app.core.time import utcnow
from app.schemas.auth import (
    NAME_ERRORS,
    NAME_NOT_VALID,
    DeleteAccountIn,
    FullNameIn,
    OwnerProofIn,
    UserOut,
)
from app.services import account_deletion, accounts, data_export

router = APIRouter(prefix="/auth/me", tags=["account"])
# Apart from the others: an error about a name never repeats what was typed.
name_router = APIRouter(
    prefix="/auth/me", tags=["account"], route_class=quiet_route(NAME_ERRORS, NAME_NOT_VALID)
)

ADMIN_CANNOT_DELETE = (
    "An admin account cannot be deleted. Ask the system owner to change its role first."
)


class ZipResponse(StreamingResponse):
    media_type = "application/zip"


@name_router.put("/name", responses={401: {}, 422: {}, 429: {}})
def put_full_name(
    body: FullNameIn, current: CurrentSessionDep, db: DbDep, limiter: LimiterDep
) -> UserOut:
    """Your own full name; null or an empty text removes it (D231)."""
    accounts.set_full_name(db, limiter, user=current.user, full_name=body.full_name)
    return UserOut.model_validate(current.user)


@router.post("/export", response_class=ZipResponse, responses={401: {}, 403: {}, 429: {}})
def export_my_data(
    body: OwnerProofIn,
    owner: OwnerCheckDep,
    db: DbDep,
    limiter: LimiterDep,
    store: FileStoreDep,
    vault: PatientVaultDep,
    reviews: ReviewVaultDep,
) -> ZipResponse:
    """Your account, scans, results and reports as one zip, made while it is sent.
    There is no Content-Length, because the size is not known at the start."""
    user = owner.confirm(body)
    content = data_export.export_own_data(db, store, vault, reviews, limiter, user=user)
    name = f"neuroscanai-data-{utcnow():%Y-%m-%d}.zip"
    return ZipResponse(content, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post(
    "/delete", status_code=status.HTTP_204_NO_CONTENT, responses={401: {}, 403: {}, 429: {}}
)
def delete_my_account(
    body: DeleteAccountIn,
    current: CurrentSessionDep,
    owner: OwnerCheckDep,
    response: Response,
    background: BackgroundTasks,
    db: DbDep,
    store: FileStoreDep,
    mailer: MailerDep,
    ip: ClientIpDep,
) -> None:
    """The account and everything in it, permanently. Signs out every device."""
    if not permissions.is_allowed(current.user, Action.DELETE_ACCOUNT):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=ADMIN_CANNOT_DELETE)
    user = owner.confirm(body, rows_may_be_added=True)
    email = account_deletion.delete_own_account(db, store, user=user, ip=ip)
    clear_session_cookies(response)
    background.add_task(send_quietly, mailer, email)
