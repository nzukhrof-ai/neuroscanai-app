"""/scans: upload a scan, and read its status and facts card.

POST /scans takes the file itself as the request body (Content-Type: application/octet-stream),
not a multipart form: a form upload is spooled by the framework to a plaintext temp file, while
the raw body can be encrypted chunk by chunk as it arrives (D50). The file name is never sent
or stored.

The upload is read by synchronous code in a worker thread (encryption, disk and database work
would otherwise block every other request); each chunk is fetched from the request stream on the
event loop as the thread needs it.
"""

import uuid
from collections.abc import Iterator
from functools import partial

import anyio
import anyio.from_thread
import anyio.to_thread
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

from app.api.deps import (
    ClientIpDep,
    CurrentSessionDep,
    DbDep,
    FileStoreDep,
    LimiterDep,
    RedisDep,
)
from app.core.permissions import Action
from app.inference.registry import active_analyzer
from app.models import ScanStatus
from app.schemas.scans import (
    BURNED_IN_NOTICE,
    UNCERTAIN_NOTICE,
    AnalyzerOut,
    ScanOut,
    ScanUploadedOut,
    error_message,
    is_uncertain,
    stored_card,
)
from app.services import scans as scan_service
from app.services import uploads
from app.services.uploads import MB, Refusal, UploadRefusedError

router = APIRouter(prefix="/scans", tags=["scans"])

UPLOAD_CONTENT_TYPE = "application/octet-stream"
SCAN_NOT_FOUND = "Scan not found."
WRONG_CONTENT_TYPE = "Send the file itself as the request body (application/octet-stream)."
BAD_LENGTH = "The Content-Length header is not a valid number."


def _refusal_text(reason: Refusal) -> tuple[int, str]:
    if reason is Refusal.UNSUPPORTED_TYPE:
        return (
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "This file type is not supported. "
            "Upload DICOM (.dcm or a .zip series), NIfTI (.nii or .nii.gz), PNG or JPEG.",
        )
    if reason is Refusal.EMPTY:
        return status.HTTP_400_BAD_REQUEST, "The file is empty. Choose a scan file and upload it."
    if reason is Refusal.TOO_LARGE_2D:
        return (
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"Image is larger than {uploads.MAX_2D_BYTES // MB} MB. Upload a smaller image.",
        )
    if reason is Refusal.TOO_LARGE_3D:
        return (
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"File is larger than {uploads.MAX_3D_BYTES // MB} MB. Upload a smaller series.",
        )
    return (
        status.HTTP_429_TOO_MANY_REQUESTS,
        f"You already have {uploads.MAX_ACTIVE_SCANS_PER_USER} scans waiting or being analysed. "
        "Wait for one to finish, then upload again.",
    )


def _refuse(code: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=code, content={"detail": detail})


def _declared_length(request: Request) -> int | None:
    raw = request.headers.get("content-length")
    if raw is None:
        return None
    if not raw.isdigit():
        raise ValueError
    return int(raw)


def _chunks_from(request: Request) -> Iterator[bytes]:
    """The request body as a plain iterator. Must be consumed in a thread started by
    anyio.to_thread, which hands each read back to the event loop."""
    stream = request.stream()

    async def next_chunk() -> bytes | None:
        try:
            return await stream.__anext__()
        except StopAsyncIteration:
            return None

    while (chunk := anyio.from_thread.run(next_chunk)) is not None:
        if chunk:
            yield chunk


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ScanUploadedOut,
    responses={400: {}, 403: {}, 413: {}, 415: {}, 429: {}},
)
async def upload_scan(
    request: Request,
    response: Response,
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    redis: RedisDep,
    store: FileStoreDep,
    ip: ClientIpDep,
) -> ScanUploadedOut | JSONResponse:
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != UPLOAD_CONTENT_TYPE:
        return _refuse(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, WRONG_CONTENT_TYPE)
    try:
        declared = _declared_length(request)
    except ValueError:
        return _refuse(status.HTTP_400_BAD_REQUEST, BAD_LENGTH)

    try:
        await anyio.to_thread.run_sync(
            partial(
                uploads.check_before_reading,
                db,
                limiter,
                user=current.user,
                ip=ip,
                declared_bytes=declared,
            )
        )
        accepted = await anyio.to_thread.run_sync(
            partial(
                uploads.receive,
                db,
                store,
                redis,
                user=current.user,
                chunks=_chunks_from(request),
                declared_bytes=declared,
            )
        )
    except UploadRefusedError as exc:
        return _refuse(*_refusal_text(exc.reason))

    response.headers["Location"] = f"/scans/{accepted.scan_id}"
    return ScanUploadedOut(scan_id=accepted.scan_id, status=ScanStatus.QUEUED)


@router.get("/analyzer", response_model=AnalyzerOut)
def get_analyzer_info(current: CurrentSessionDep) -> AnalyzerOut:
    """The analyzer new uploads are analysed with, and whether it is a mock whose results mean
    nothing medically. The interface shows a notice while it is (D85). Declared before
    /{scan_id}, which would otherwise take the path."""
    analyzer = active_analyzer()
    return AnalyzerOut(name=analyzer.name, mock=analyzer.is_mock)


@router.get("/{scan_id}", response_model=ScanOut, responses={403: {}, 404: {}})
def get_scan(scan_id: uuid.UUID, current: CurrentSessionDep, db: DbDep) -> ScanOut:
    """Status of one of your own scans, and its facts card once it is done. Poll this while the
    status is queued or processing; polling is not written to the audit log."""
    try:
        scan = scan_service.get_own_scan(db, current.user, scan_id, Action.VIEW_SCAN)
    except scan_service.ScanNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=SCAN_NOT_FOUND) from None
    facts = stored_card(scan_service.latest_facts(db, scan))
    return ScanOut(
        id=scan.id,
        status=scan.status,
        upload_format=scan.upload_format,
        input_type=scan.input_type,
        burned_in_text_warning=BURNED_IN_NOTICE if scan.burned_in_text_warning else None,
        error=error_message(scan.error_code),
        facts=facts,
        uncertain=UNCERTAIN_NOTICE if is_uncertain(facts) else None,
        created_at=scan.created_at,
        finished_at=scan.finished_at,
    )
