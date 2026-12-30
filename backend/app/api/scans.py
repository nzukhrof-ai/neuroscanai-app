"""/scans: upload a scan, read its status and facts card, fetch its image and mask.

A 3D study (T1C + T2, D177) is uploaded in two requests: POST /scans/studies with the T1C starts it
(status awaiting_files), PUT /scans/{id}/sequences/t2 with the T2 completes and queues it.

A whole examination (POST /scans/studies/examination, D227) is one zip that holds both. When an
upload holds several series the study waits (status choosing_series): GET /scans/{id}/series lists
them, POST /scans/{id}/series says which is the T1C, the T2 or both.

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
from collections.abc import Callable, Iterator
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
    SIGN_IN_REQUIRED,
    ClientIpDep,
    CurrentSession,
    CurrentSessionDep,
    DbDep,
    FileStoreDep,
    LimiterDep,
    PatientVaultDep,
    RedisDep,
)
from app.core.crypto import DecryptionError
from app.core.permissions import Action
from app.core.rate_limit import RateLimiter
from app.inference.contract import TumorLabel
from app.inference.registry import ANALYZER_FOR, is_mock
from app.models import DEFAULT_SEQUENCE, FileKind, InputType, MriSequence, ScanStatus
from app.schemas.patient_details import PatientDetails
from app.schemas.scans import (
    AnalyzerOut,
    AnalyzersOut,
    DashboardOut,
    DashboardRowOut,
    DashboardScanOut,
    PatientShownOut,
    ResultOut,
    ScanListItem,
    ScanListOut,
    ScanOut,
    ScanSummaryOut,
    ScanUploadedOut,
    SeriesChoiceIn,
    SeriesListOut,
    checks_disagree,
    scan_out,
    series_list_out,
    stored_card,
)
from app.services import patient_details as patient_service
from app.services import reports as report_service
from app.services import scan_list, uploads
from app.services import scans as scan_service
from app.services import series as series_service
from app.services.paging import BadCursorError
from app.services.scan_list import ScanRow, StatusFilter
from app.services.series import ChoiceRefusal, ChoiceRefusedError
from app.services.storage import FileStore, FileTooLargeError
from app.services.uploads import MB, Refusal, UploadRefusedError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/scans", tags=["scans"])

UPLOAD_CONTENT_TYPE = "application/octet-stream"
SCAN_NOT_FOUND = "Scan not found."
DASHBOARD_ROWS = 5
BAD_CURSOR = "This page of the list is not valid. Load the list again."
NO_IMAGE = "There is no image for this scan."
NO_T2 = "There is no T2 image for this scan."
NO_MASK = "There is no tumor outline for this scan."
NO_MESH = "There is no 3D model for this scan."
NO_CANONICAL = "There is no converted image for this scan."
FILE_UNREADABLE = "The stored file could not be read. Upload the scan again."
WRONG_CONTENT_TYPE = "Send the file itself as the request body (application/octet-stream)."
BAD_LENGTH = "The Content-Length header is not a valid number."
UPLOAD_CUT_OFF = "The upload was cancelled or the connection was lost."
STUDY_NOT_FOUND = "3D study not found."
NO_PREVIEW = "There is no picture for this series."
CHOICE_REFUSED: dict[ChoiceRefusal, tuple[int, str]] = {
    ChoiceRefusal.NOT_CHOOSING: (
        status.HTTP_409_CONFLICT,
        "This study is not waiting for a choice of series.",
    ),
    ChoiceRefusal.NOT_ON_THE_LIST: (
        status.HTTP_400_BAD_REQUEST,
        "Choose one series from the list for each sequence that is asked for.",
    ),
    ChoiceRefusal.SAME_SERIES: (
        status.HTTP_409_CONFLICT,
        "The T1C and the T2 are the same series. Choose two different ones.",
    ),
    ChoiceRefusal.DIFFERENT_EXAMINATION: (
        status.HTTP_409_CONFLICT,
        "These two series are from different patients or examinations. "
        "Choose a T1C and T2 from the same examination.",
    ),
    ChoiceRefusal.DIFFERENT_GRID: (  # the owner's words
        status.HTTP_409_CONFLICT,
        "These two series are on different grids. Choose a T1C and T2 from the same examination.",
    ),
}


def _refusal_text(reason: Refusal) -> tuple[int, str]:
    if reason is Refusal.UNSUPPORTED_TYPE:
        return (
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "This file type is not supported. For 2D, upload a PNG or JPEG.",
        )
    if reason is Refusal.DICOM_AS_2D:  # the owner's words
        return (
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "For 2D, upload a PNG or JPEG. DICOM scans go under 3D study.",
        )
    if reason is Refusal.NIFTI_AS_2D:
        return (
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "For 2D, upload a PNG or JPEG. NIfTI scans go under 3D study.",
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
    if reason is Refusal.ACCOUNT_GONE:
        return status.HTTP_401_UNAUTHORIZED, SIGN_IN_REQUIRED
    if reason is Refusal.NOT_A_STUDY_FORMAT:
        return (
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "A 3D study takes NIfTI files (.nii or .nii.gz) or DICOM series. "
            "Upload a PNG or JPEG image as a 2D analysis.",
        )
    if reason is Refusal.NOT_AN_EXAMINATION:
        return (
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "A whole examination is a .zip of its DICOM files. Upload NIfTI files as T1C and T2.",
        )
    if reason is Refusal.NOT_WAITING:
        return (
            status.HTTP_409_CONFLICT,
            "This 3D study is not waiting for files any more. Start a new 3D study.",
        )
    if reason is Refusal.SEQUENCE_PRESENT:
        return status.HTTP_409_CONFLICT, "This file of the 3D study has been uploaded already."
    if reason is Refusal.NOT_A_STUDY_SEQUENCE:
        return status.HTTP_400_BAD_REQUEST, "A 3D study takes a T2 file after its T1C."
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


Receive = Callable[[Iterator[bytes], int | None], uploads.Accepted]


async def _upload(
    request: Request,
    current: CurrentSession,
    db: Session,
    limiter: RateLimiter,
    ip: str,
    receive: Receive,
    *,
    new_scan: bool = True,
    before_reading: Callable[[], None] | None = None,
) -> uploads.Accepted | JSONResponse:
    """The steps every upload shares: content type, declared length, the checks before reading,
    then the body, read in a worker thread."""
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
                new_scan=new_scan,
            )
        )
        if before_reading is not None:
            await anyio.to_thread.run_sync(before_reading)
        return await anyio.to_thread.run_sync(receive, _chunks_from(request), declared)
    except UploadRefusedError as exc:
        return _refuse(*_refusal_text(exc.reason))
    except uploads.StudyNotFoundError:
        return _refuse(status.HTTP_404_NOT_FOUND, STUDY_NOT_FOUND)
    except ClientDisconnect:
        # The user pressed Cancel, closed the page or lost the connection. An ordinary event, not a
        # server error: the partial file is already deleted, and nobody is left to read this reply.
        logger.info("an upload was cut off before its end; nothing was kept")
        return _refuse(status.HTTP_400_BAD_REQUEST, UPLOAD_CUT_OFF)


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
    """One 2D image: PNG or JPEG (D192). DICOM and NIfTI are refused from their first bytes: they
    go into a 3D study (T1C + T2, D171)."""

    def receive(chunks: Iterator[bytes], declared: int | None) -> uploads.Accepted:
        return uploads.receive(
            db, store, redis, user=current.user, chunks=chunks, declared_bytes=declared
        )

    accepted = await _upload(request, current, db, limiter, ip, receive)
    if isinstance(accepted, JSONResponse):
        return accepted
    response.headers["Location"] = f"/scans/{accepted.scan_id}"
    return ScanUploadedOut(scan_id=accepted.scan_id, status=ScanStatus.QUEUED)


@router.post(
    "/studies",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ScanUploadedOut,
    responses={400: {}, 403: {}, 413: {}, 415: {}, 429: {}},
)
async def start_study(
    request: Request,
    response: Response,
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    store: FileStoreDep,
    ip: ClientIpDep,
) -> ScanUploadedOut | JSONResponse:
    """The T1C of a new 3D study (NIfTI, or a DICOM series as a zip). The scan then waits for its
    T2 (PUT /scans/{id}/sequences/t2) for up to 30 minutes."""

    def receive(chunks: Iterator[bytes], declared: int | None) -> uploads.Accepted:
        return uploads.start_study(
            db, store, user=current.user, chunks=chunks, declared_bytes=declared
        )

    accepted = await _upload(request, current, db, limiter, ip, receive)
    if isinstance(accepted, JSONResponse):
        return accepted
    response.headers["Location"] = f"/scans/{accepted.scan_id}"
    return ScanUploadedOut(scan_id=accepted.scan_id, status=ScanStatus.AWAITING_FILES)


@router.post(
    "/studies/examination",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ScanUploadedOut,
    responses={400: {}, 403: {}, 413: {}, 415: {}, 429: {}},
)
async def start_examination(
    request: Request,
    response: Response,
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    redis: RedisDep,
    store: FileStoreDep,
    ip: ClientIpDep,
) -> ScanUploadedOut | JSONResponse:
    """A 3D study from one zip with the DICOM files of a whole examination. Its series are listed
    next, and the T1C and the T2 are chosen from the list (D227)."""

    def receive(chunks: Iterator[bytes], declared: int | None) -> uploads.Accepted:
        return uploads.start_examination(
            db, store, redis, user=current.user, chunks=chunks, declared_bytes=declared
        )

    accepted = await _upload(request, current, db, limiter, ip, receive)
    if isinstance(accepted, JSONResponse):
        return accepted
    response.headers["Location"] = f"/scans/{accepted.scan_id}"
    return ScanUploadedOut(scan_id=accepted.scan_id, status=ScanStatus.QUEUED)


@router.put(
    "/{scan_id}/sequences/{sequence}",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ScanUploadedOut,
    responses={400: {}, 403: {}, 404: {}, 409: {}, 413: {}, 415: {}, 429: {}},
)
async def add_study_sequence(
    scan_id: uuid.UUID,
    sequence: MriSequence,
    request: Request,
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    redis: RedisDep,
    store: FileStoreDep,
    ip: ClientIpDep,
) -> ScanUploadedOut | JSONResponse:
    """A later file of one of your own 3D studies (today: the T2). The study is then queued.
    Checked before the body is read, and again under a lock after it."""

    def before_reading() -> None:
        uploads.check_sequence_wanted(db, current.user, scan_id, sequence)
        db.rollback()  # no transaction is held while the body arrives

    def receive(chunks: Iterator[bytes], declared: int | None) -> uploads.Accepted:
        return uploads.add_sequence(
            db,
            store,
            redis,
            user=current.user,
            scan_id=scan_id,
            sequence=sequence,
            chunks=chunks,
            declared_bytes=declared,
        )

    accepted = await _upload(
        request,
        current,
        db,
        limiter,
        ip,
        receive,
        new_scan=False,
        before_reading=before_reading,
    )
    if isinstance(accepted, JSONResponse):
        return accepted
    return ScanUploadedOut(scan_id=accepted.scan_id, status=ScanStatus.QUEUED)


@router.post(
    "/{scan_id}/sequences/t2/missing",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ScanUploadedOut,
    responses={403: {}, 404: {}, 409: {}},
)
def start_study_without_t2(
    scan_id: uuid.UUID, current: CurrentSessionDep, db: DbDep, redis: RedisDep
) -> ScanUploadedOut | JSONResponse:
    """Analyse one of your own waiting 3D studies without a T2. The result says the outline may be
    less accurate (D181)."""
    try:
        uploads.start_without_t2(db, redis, user=current.user, scan_id=scan_id)
    except uploads.StudyNotFoundError:
        return _refuse(status.HTTP_404_NOT_FOUND, STUDY_NOT_FOUND)
    except UploadRefusedError as exc:
        return _refuse(*_refusal_text(exc.reason))
    return ScanUploadedOut(scan_id=scan_id, status=ScanStatus.QUEUED)


@router.get("/analyzer", response_model=AnalyzersOut)
def get_analyzer_info(current: CurrentSessionDep) -> AnalyzersOut:
    """The analyzers new uploads get, for 2D images and for 3D volumes, and whether each is a mock
    whose results mean nothing medically. The interface shows a notice while one is (D85).
    Declared before /{scan_id}, which would otherwise take the path."""

    def out(kind: InputType) -> AnalyzerOut:
        name = ANALYZER_FOR[kind]
        return AnalyzerOut(name=name, mock=is_mock(name))

    return AnalyzersOut(image_2d=out(InputType.IMAGE_2D), volume_3d=out(InputType.VOLUME_3D))


def _list_item(row: ScanRow) -> ScanListItem:
    card = stored_card(row.analysis.facts if row.analysis else None)
    kind = card.tumor_type if card else None
    name = row.analysis.model_name if row.analysis else None
    disagree = checks_disagree(row.analysis) is not None
    return ScanListItem(
        id=row.scan.id,
        status=row.scan.status,
        upload_format=row.scan.upload_format,
        input_type=row.scan.input_type,
        result=ResultOut(
            label=kind.label,
            confidence=None if disagree else kind.confidence,
            uncertain=kind.uncertain,
            checks_disagree=disagree,
        )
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
    vault: PatientVaultDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    after: Annotated[str | None, Query(max_length=64)] = None,
    scan_status: Annotated[StatusFilter | None, Query(alias="status")] = None,
    result: TumorLabel | None = None,
    uncertain: bool = False,
    patient_ids: bool = False,
) -> ScanListOut:
    """Your own scans, newest first. Not written to the audit log, like status checks; except with
    `patient_ids`, when a page shows any: one entry (D208)."""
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
    items = [_list_item(row) for row in page.rows]
    if patient_ids:
        ids = patient_service.patient_ids(db, vault, current.user, [item.id for item in items])
        items = [item.model_copy(update={"patient_id": ids.get(item.id)}) for item in items]
    return ScanListOut(scans=items, total=page.total, next=page.next_cursor)


@router.get("/summary", response_model=ScanSummaryOut, responses={403: {}})
def get_summary(current: CurrentSessionDep, db: DbDep, since: AwareDatetime) -> ScanSummaryOut:
    """Counts for the dashboard. `since` is the start of the month where the user is, which the
    server cannot know. Declared before /{scan_id}, like /analyzer."""
    counts = scan_list.count_own_scans(db, current.user, since=since)
    return ScanSummaryOut(
        analysed_since=counts.analysed_since,
        active=counts.active,
        uncertain=counts.uncertain,
        to_review=counts.to_review,
        approved=counts.approved,
    )


def _patient_shown(
    found: dict[uuid.UUID, PatientDetails | None], scan_id: uuid.UUID
) -> PatientShownOut:
    if scan_id not in found:
        return PatientShownOut()
    details = found[scan_id]
    if details is None:
        return PatientShownOut(unreadable=True)
    return PatientShownOut(name=details.name, patient_id=details.patient_id)


@router.get("/dashboard", response_model=DashboardOut, responses={403: {}})
def get_dashboard(current: CurrentSessionDep, db: DbDep, vault: PatientVaultDep) -> DashboardOut:
    """Your newest scans and your newest finished 3D scan, with patient name and ID. One request, so
    that a page that shows any of them writes one audit entry (D231). Declared before /{scan_id},
    like /summary."""
    rows = scan_list.list_own_scans(db, current.user, limit=DASHBOARD_ROWS).rows
    recent = [_list_item(row) for row in rows]
    latest: ScanOut | None = None
    scan = scan_list.latest_finished_3d(db, current.user)
    if scan is not None:
        analysis = scan_service.latest_analysis(db, scan)
        latest = scan_out(scan, analysis, report_service.report_of(db, analysis))
    shown = {item.id for item in recent} | ({latest.id} if latest else set())
    found = patient_service.for_dashboard(db, vault, current.user, shown)
    return DashboardOut(
        recent=[DashboardRowOut(scan=i, patient=_patient_shown(found, i.id)) for i in recent],
        latest_3d=DashboardScanOut(scan=latest, patient=_patient_shown(found, latest.id))
        if latest
        else None,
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
    return scan_out(scan, analysis, report_service.report_of(db, analysis))


def _series_problem(scan_id: uuid.UUID, exc: Exception) -> JSONResponse:
    if isinstance(exc, scan_service.ScanNotFoundError):
        return _refuse(status.HTTP_404_NOT_FOUND, SCAN_NOT_FOUND)
    if isinstance(exc, ChoiceRefusedError):
        return _refuse(*CHOICE_REFUSED[exc.reason])
    logger.error("scan %s: the list of its series is missing or failed its check", scan_id)
    return _refuse(status.HTTP_500_INTERNAL_SERVER_ERROR, FILE_UNREADABLE)


_SERIES_ERRORS = (
    scan_service.ScanNotFoundError,
    ChoiceRefusedError,
    DecryptionError,
    FileTooLargeError,
    OSError,
)


@router.get(
    "/{scan_id}/series",
    response_model=SeriesListOut,
    responses={403: {}, 404: {}, 409: {}, 500: {}},
)
def list_series(
    scan_id: uuid.UUID, current: CurrentSessionDep, db: DbDep, store: FileStoreDep
) -> SeriesListOut | JSONResponse:
    """The series in the upload of one of your own studies, while it waits for your choice."""
    try:
        scan, listed = series_service.list_own_series(db, store, user=current.user, scan_id=scan_id)
    except _SERIES_ERRORS as exc:
        return _series_problem(scan_id, exc)
    return series_list_out(scan, listed)


@router.get(
    "/{scan_id}/series/{number}/preview",
    response_class=Response,
    responses={403: {}, 404: {}, 409: {}, 500: {}},
)
def get_series_preview(
    scan_id: uuid.UUID,
    number: int,
    current: CurrentSessionDep,
    db: DbDep,
    store: FileStoreDep,
) -> Response:
    """The middle slice of a series as a small PNG, made from its pixels only."""
    try:
        picture = series_service.own_preview(
            db, store, user=current.user, scan_id=scan_id, number=number
        )
    except series_service.PreviewNotFoundError:
        return _refuse(status.HTTP_404_NOT_FOUND, NO_PREVIEW)
    except _SERIES_ERRORS as exc:
        return _series_problem(scan_id, exc)
    return Response(
        picture, media_type=scan_service.PNG, headers={"Content-Disposition": "attachment"}
    )


@router.post(
    "/{scan_id}/series",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ScanUploadedOut,
    responses={400: {}, 403: {}, 404: {}, 409: {}, 500: {}},
)
def choose_series(
    scan_id: uuid.UUID,
    choice: SeriesChoiceIn,
    current: CurrentSessionDep,
    db: DbDep,
    redis: RedisDep,
    store: FileStoreDep,
) -> ScanUploadedOut | JSONResponse:
    """Continue with these series. All others are deleted at once. A pair that cannot be analysed
    together is refused before anything is deleted."""
    picked = {MriSequence.T1C: choice.t1c, MriSequence.T2: choice.t2}
    try:
        series_service.choose(
            db,
            store,
            redis,
            user=current.user,
            scan_id=scan_id,
            chosen={role: number for role, number in picked.items() if number is not None},
        )
    except _SERIES_ERRORS as exc:
        return _series_problem(scan_id, exc)
    return ScanUploadedOut(scan_id=scan_id, status=ScanStatus.QUEUED)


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
    sequence: MriSequence = DEFAULT_SEQUENCE,
) -> Response:
    try:
        opened = scan_service.open_own_file(
            db,
            store,
            limiter,
            user=current.user,
            scan_id=scan_id,
            kind=kind,
            sequence=sequence,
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
    "/{scan_id}/image/t2",
    response_class=StreamingResponse,
    responses={403: {}, 404: {}, 429: {}, 500: {}},
)
def get_scan_image_t2(
    scan_id: uuid.UUID,
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    store: FileStoreDep,
) -> Response:
    """The cleaned T2 (.nii.gz) of one of your own finished 3D studies, on the grid of its T1C,
    which is the study's image."""
    return _send_file(
        scan_id, FileKind.IMAGE, NO_T2, current, db, limiter, store, sequence=MriSequence.T2
    )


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


@router.get(
    "/{scan_id}/mesh",
    response_class=StreamingResponse,
    responses={403: {}, 404: {}, 429: {}, 500: {}},
)
def get_scan_mesh(
    scan_id: uuid.UUID,
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    store: FileStoreDep,
) -> Response:
    """The tumor and the head as surfaces, for the 3D view of one of your own finished 3D scans
    (format: app/services/mesh.py). 404 without a tumor, and until build-meshes was run for
    scans from before D217."""
    return _send_file(scan_id, FileKind.MESH, NO_MESH, current, db, limiter, store)


@router.get(
    "/{scan_id}/canonical",
    response_class=StreamingResponse,
    responses={403: {}, 404: {}, 429: {}, 500: {}},
)
def get_scan_canonical(
    scan_id: uuid.UUID,
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    store: FileStoreDep,
) -> Response:
    """One of your own 2D images as the models saw it (PNG, D258). 404 when it was analysed as
    uploaded (ROBUST_2D_PREPROCESS=off, and scans from before D258), and for 3D scans."""
    return _send_file(scan_id, FileKind.CANONICAL, NO_CANONICAL, current, db, limiter, store)
