"""/auth/me/...: the user's own account as a whole. Under /auth, which Caddy already sends to the
API (D75)."""

import logging

import anyio.to_thread
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from starlette.requests import ClientDisconnect

from app.api.cookies import clear_session_cookies
from app.api.deps import (
    ClientIpDep,
    CurrentSessionDep,
    DbDep,
    FileStoreDep,
    LimiterDep,
    MailerDep,
    PatientVaultDep,
    PhotoVaultDep,
    ReviewVaultDep,
)
from app.api.owner_check import OwnerCheckDep
from app.api.quiet import quiet_route
from app.core import permissions
from app.core.crypto import DecryptionError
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
from app.services import account_deletion, accounts, data_export, profile_photo

router = APIRouter(prefix="/auth/me", tags=["account"])
# Apart from the others: an error about a name never repeats what was typed.
name_router = APIRouter(
    prefix="/auth/me", tags=["account"], route_class=quiet_route(NAME_ERRORS, NAME_NOT_VALID)
)

ADMIN_CANNOT_DELETE = (
    "An admin account cannot be deleted. Ask the system owner to change its role first."
)

PHOTO_TYPE = "Use a PNG or JPEG picture."
PHOTO_TOO_LARGE = "The picture is larger than 5 MB. Use a smaller one."
PHOTO_TOO_MANY_PIXELS = "The picture has too many pixels. Use a smaller one."
PHOTO_UNREADABLE = "The picture could not be read. Try another one."
PHOTO_CONTENT_TYPE = "Send the picture itself as the request body (application/octet-stream)."
PHOTO_CUT_OFF = "The upload was cut off. Try again."
NO_PHOTO = "There is no profile photo."
PHOTO_DAMAGED = "The photo could not be opened. Remove it, then add it again."

logger = logging.getLogger(__name__)


class JpegResponse(Response):
    media_type = "image/jpeg"


class ZipResponse(StreamingResponse):
    media_type = "application/zip"


@name_router.put("/name", responses={401: {}, 422: {}, 429: {}})
def put_full_name(
    body: FullNameIn, current: CurrentSessionDep, db: DbDep, limiter: LimiterDep
) -> UserOut:
    """Your own full name; null or an empty text removes it (D231)."""
    accounts.set_full_name(db, limiter, user=current.user, full_name=body.full_name)
    return UserOut.model_validate(current.user)


@router.post("/dismiss-two-factor-tip", responses={401: {}})
def dismiss_two_factor_tip(current: CurrentSessionDep, db: DbDep) -> UserOut:
    """Close the dashboard's two-factor banner for good, in every browser (D250)."""
    accounts.dismiss_two_factor_tip(db, user=current.user)
    return UserOut.model_validate(current.user)


@router.get("/photo", response_class=JpegResponse, responses={401: {}, 404: {}, 500: {}})
def get_photo(current: CurrentSessionDep, db: DbDep, vault: PhotoVaultDep) -> JpegResponse:
    """Your own profile photo. There is no address for anybody else's (D248)."""
    try:
        photo = profile_photo.read_photo(db, vault, current.user)
    except DecryptionError:
        logger.error("the profile photo of an account failed its check")
        raise HTTPException(500, detail=PHOTO_DAMAGED) from None
    if photo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=NO_PHOTO)
    return JpegResponse(photo)


async def _read_photo(request: Request) -> bytes:
    """The body in memory, never more of it than a photo may have."""
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind != "application/octet-stream":
        raise HTTPException(415, detail=PHOTO_CONTENT_TYPE)
    data = bytearray()
    try:
        async for chunk in request.stream():
            data += chunk
            if len(data) > profile_photo.MAX_PHOTO_BYTES:
                raise HTTPException(413, detail=PHOTO_TOO_LARGE)
    except ClientDisconnect:
        raise HTTPException(400, detail=PHOTO_CUT_OFF) from None
    return bytes(data)


@router.put("/photo", responses={400: {}, 401: {}, 413: {}, 415: {}, 422: {}, 429: {}})
async def put_photo(
    request: Request,
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    vault: PhotoVaultDep,
) -> UserOut:
    """Your profile photo: a PNG or JPEG of at most 5 MB as the request body. It is cut to a square
    and stored as a new, encrypted JPEG; the original is not kept (D248)."""
    await anyio.to_thread.run_sync(profile_photo.may_change, limiter, current.user)
    data = await _read_photo(request)

    def save() -> UserOut:
        profile_photo.save_photo(db, vault, user=current.user, data=data)
        return UserOut.model_validate(current.user)

    try:
        return await anyio.to_thread.run_sync(save)
    except profile_photo.PhotoTypeError:
        raise HTTPException(415, detail=PHOTO_TYPE) from None
    except profile_photo.PhotoTooLargeError:
        raise HTTPException(413, detail=PHOTO_TOO_LARGE) from None
    except profile_photo.PhotoTooManyPixelsError:
        raise HTTPException(422, detail=PHOTO_TOO_MANY_PIXELS) from None
    except profile_photo.PhotoUnreadableError:
        raise HTTPException(422, detail=PHOTO_UNREADABLE) from None


@router.delete("/photo", responses={401: {}})
def delete_photo(current: CurrentSessionDep, db: DbDep) -> UserOut:
    """Removes it for good. Without a photo nothing happens."""
    profile_photo.remove_photo(db, user=current.user)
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
    photos: PhotoVaultDep,
) -> ZipResponse:
    """Your account, scans, results and reports as one zip, made while it is sent.
    There is no Content-Length, because the size is not known at the start."""
    user = owner.confirm(body)
    content = data_export.export_own_data(db, store, vault, reviews, photos, limiter, user=user)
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
