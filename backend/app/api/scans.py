"""/scans: upload a scan, read its status and facts card, fetch its image and mask.

POST /scans takes the file itself as the request body (Content-Type: application/octet-stream),
not a multipart form: a form upload is spooled by the framework to a plaintext temp file, while
the raw body can be encrypted chunk by chunk as it arrives (D50). The file name is never sent
or stored.

The upload is read by synchronous code in a worker thread (encryption, disk and database work
would otherwise block every other request); each chunk is fetched from the request stream on the
event loop as the thread needs it.
"""

import logging
import uuid
from collections.abc import Iterator
from functools import partial
from typing import Annotated

import anyio
import anyio.from_thread
import anyio.to_thread
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import AwareDatetime
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from app.api.deps import (
    ClientIpDep,
    CurrentSession,
    CurrentSessionDep,
    DbDep,
    FileStoreDep,
    LimiterDep,
    RedisDep,
)
from app.core.crypto import DecryptionError
from app.core.permissions import Action
from app.core.rate_limit import RateLimiter
from app.inference.contract import TumorLabel
from app.inference.registry import active_analyzer, is_mock
from app.models import FileKind, ScanStatus
from app.schemas.scans import (
    BURNED_IN_NOTICE,
    ORIENTATION_NOTICE,
    UNCERTAIN_NOTICE,
    AnalyzerOut,
    ResultOut,
    ScanListItem,
    ScanListOut,
    ScanOut,
    ScanSummaryOut,
    ScanUploadedOut,
    error_message,
    is_uncertain,
    stored_card,
)
from app.services import reports as report_service
from app.services import scan_list, uploads
from app.services import scans as scan_service
from app.services.scan_list import BadCursorError, ScanRow, StatusFilter
from app.services.storage import FileStore
from app.services.uploads import MB, Refusal, UploadRefusedError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/scans", tags=["scans"])

UPLOAD_CONTENT_TYPE = "application/octet-stream"
SCAN_NOT_FOUND = "Scan not found."
BAD_CURSOR = "This page of the list is not valid. Load the list again."
NO_IMAGE = "There is no image for this scan."
NO_MASK = "There is no tumor outline for this scan."
FILE_UNREADABLE = "The stored file could not be read. Upload the scan again."
WRONG_CONTENT_TYPE = "Send the file itself as the request body (application/octet-stream)."
BAD_LENGTH = "The Content-Length header is not a valid number."
UPLOAD_CUT_OFF = "The upload was cancelled or the connection was lost."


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
    except ClientDisconnect:
        # The user pressed Cancel, closed the page or lost the connection. An ordinary event, not a
        # server error: the partial file is already deleted, and nobody is left to read this reply.
        logger.info("an upload was cut off before its end; nothing was kept")
        return _refuse(status.HTTP_400_BAD_REQUEST, UPLOAD_CUT_OFF)

    response.headers["Location"] = f"/scans/{accepted.scan_id}"
    return ScanUploadedOut(scan_id=accepted.scan_id, status=ScanStatus.QUEUED)


@router.get("/analyzer", response_model=AnalyzerOut)
def get_analyzer_info(current: CurrentSessionDep) -> AnalyzerOut:
    """The analyzer new uploads are analysed with, and whether it is a mock whose results mean
    nothing medically. The interface shows a notice while it is (D85). Declared before
    /{scan_id}, which would otherwise take the path."""
    analyzer = active_analyzer()
    return AnalyzerOut(name=analyzer.name, mock=analyzer.is_mock)


def _list_item(row: ScanRow) -> ScanListItem:
    card = stored_card(row.analysis.facts if row.analysis else None)
    kind = card.tumor_type if card else None
    name = row.analysis.model_name if row.analysis else None
    return ScanListItem(
        id=row.scan.id,
        status=row.scan.status,
        upload_format=row.scan.upload_format,
        input_type=row.scan.input_type,
        result=ResultOut(label=kind.label, confidence=kind.confidence, uncertain=kind.uncertain)
        if kind
        else None,
        analyzer=AnalyzerOut(name=name, mock=is_mock(name)) if name else None,
        report=row.report,
        created_at=row.scan.created_at,
        finished_at=row.scan.finished_at,
    )


@router.get("", response_model=ScanListOut, responses={400: {}, 403: {}})
def list_scans(
    current: CurrentSessionDep,
    db: DbDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    after: Annotated[str | None, Query(max_length=64)] = None,
    scan_status: Annotated[StatusFilter | None, Query(alias="status")] = None,
    result: TumorLabel | None = None,
    uncertain: bool = False,
) -> ScanListOut:
    """Your own scans, newest first. Not written to the audit log, like status checks."""
    try:
        page = scan_list.list_own_scans(
            db,
            current.user,
            limit=limit,
            after=after,
            status=scan_status,
            result=result,
            uncertain=uncertain,
        )
    except BadCursorError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=BAD_CURSOR) from None
    return ScanListOut(
        scans=[_list_item(row) for row in page.rows], total=page.total, next=page.next_cursor
    )


@router.get("/summary", response_model=ScanSummaryOut, responses={403: {}})
def get_summary(current: CurrentSessionDep, db: DbDep, since: AwareDatetime) -> ScanSummaryOut:
    """Counts for the dashboard. `since` is the start of the month where the user is, which the
    server cannot know. Declared before /{scan_id}, like /analyzer."""
    counts = scan_list.count_own_scans(db, current.user, since=since)
    return ScanSummaryOut(
        analysed_since=counts.analysed_since, active=counts.active, uncertain=counts.uncertain
    )


@router.get("/{scan_id}", response_model=ScanOut, responses={403: {}, 404: {}})
def get_scan(scan_id: uuid.UUID, current: CurrentSessionDep, db: DbDep) -> ScanOut:
    """Status of one of your own scans, and its facts card once it is done. Poll this while the
    status is queued or processing; polling is not written to the audit log."""
    try:
        scan = scan_service.get_own_scan(db, current.user, scan_id, Action.VIEW_SCAN)
    except scan_service.ScanNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=SCAN_NOT_FOUND) from None
    analysis = scan_service.latest_analysis(db, scan)
    facts = stored_card(analysis.facts if analysis else None)
    analyzer = (
        AnalyzerOut(name=analysis.model_name, mock=is_mock(analysis.model_name))
        if analysis
        else None
    )
    report = report_service.report_of(db, analysis)
    return ScanOut(
        id=scan.id,
        status=scan.status,
        upload_format=scan.upload_format,
        input_type=scan.input_type,
        burned_in_text_warning=BURNED_IN_NOTICE if scan.burned_in_text_warning else None,
        orientation_warning=ORIENTATION_NOTICE if scan.orientation_missing else None,
        error=error_message(scan.error_code),
        facts=facts,
        uncertain=UNCERTAIN_NOTICE if is_uncertain(facts) else None,
        analyzer=analyzer,
        report=report.status if report else None,
        created_at=scan.created_at,
        finished_at=scan.finished_at,
    )


@router.delete("/{scan_id}", status_code=status.HTTP_204_NO_CONTENT, responses={403: {}, 404: {}})
def delete_scan(
    scan_id: uuid.UUID, current: CurrentSessionDep, db: DbDep, store: FileStoreDep
) -> None:
    """Delete one of your own scans for good: image, outline, result, report and their keys. Also
    while it is waiting or being analysed."""
    try:
        scan_service.delete_own_scan(db, store, user=current.user, scan_id=scan_id)
    except scan_service.ScanNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=SCAN_NOT_FOUND) from None


def _send_file(
    scan_id: uuid.UUID,
    kind: FileKind,
    missing: str,
    current: CurrentSession,
    db: Session,
    limiter: RateLimiter,
    store: FileStore,
) -> Response:
    try:
        opened = scan_service.open_own_file(
            db, store, limiter, user=current.user, scan_id=scan_id, kind=kind
        )
    except scan_service.ScanNotFoundError:
        return _refuse(status.HTTP_404_NOT_FOUND, SCAN_NOT_FOUND)
    except scan_service.FileNotAvailableError:
        return _refuse(status.HTTP_404_NOT_FOUND, missing)
    except (DecryptionError, OSError):
        logger.error("scan %s: stored %s missing or failed its check", scan_id, kind.value)
        return _refuse(status.HTTP_500_INTERNAL_SERVER_ERROR, FILE_UNREADABLE)
    return StreamingResponse(
        opened.chunks,
        media_type=opened.media_type,
        headers={"Content-Length": str(opened.size), "Content-Disposition": "attachment"},
    )


@router.get(
    "/{scan_id}/image",
    response_class=StreamingResponse,
    responses={403: {}, 404: {}, 429: {}, 500: {}},
)
def get_scan_image(
    scan_id: uuid.UUID,
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    store: FileStoreDep,
) -> Response:
    """The cleaned image of one of your own finished scans: PNG for a PNG or JPEG upload,
    otherwise NIfTI (.nii.gz). The raw upload is never served."""
    return _send_file(scan_id, FileKind.IMAGE, NO_IMAGE, current, db, limiter, store)


@router.get(
    "/{scan_id}/mask",
    response_class=StreamingResponse,
    responses={403: {}, 404: {}, 429: {}, 500: {}},
)
def get_scan_mask(
    scan_id: uuid.UUID,
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    store: FileStoreDep,
) -> Response:
    """The tumor mask (.nii.gz) of one of your own finished scans, on the image's own grid."""
    return _send_file(scan_id, FileKind.MASK, NO_MASK, current, db, limiter, store)
