"""/scans/{id}/report: ask for the report about a finished scan, read it, download it."""

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status

from app.api.deps import (
    CurrentSessionDep,
    DbDep,
    FileStoreDep,
    LimiterDep,
    PatientVaultDep,
    RedisDep,
    ReviewVaultDep,
)
from app.api.scans import SCAN_NOT_FOUND
from app.core.crypto import DecryptionError
from app.core.local_time import MAX_ZONE_NAME, zone_of
from app.reports.pdf import render_pdf
from app.reports.picture import picture_for_pdf
from app.schemas.reports import ReportOut, ReportRequestedOut, report_out
from app.services import reports as report_service
from app.services.scans import ScanNotFoundError
from app.services.storage import FileTooLargeError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/scans", tags=["reports"])

# The browser's time zone by name, for the dates in the report; UTC without it (D190).
TimeZoneName = Annotated[str | None, Query(alias="tz", max_length=MAX_ZONE_NAME)]

NO_RESULT = "There is no result to write a report about."
NO_REPORT = "There is no report for this scan."
NOT_READY = "The report is not finished."
REPORT_UNREADABLE = "The stored report could not be read."


@contextmanager
def report_errors(scan_id: uuid.UUID) -> Iterator[None]:
    """The replies when a stored report cannot be opened, the same for every route."""
    try:
        yield
    except ScanNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=SCAN_NOT_FOUND) from None
    except report_service.ReportNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=NO_REPORT) from None
    except report_service.ReportNotReadyError:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=NOT_READY) from None
    except (DecryptionError, FileTooLargeError, OSError, ValueError):
        logger.error("scan %s: the stored report is missing or failed its check", scan_id)
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, detail=REPORT_UNREADABLE
        ) from None


@router.post(
    "/{scan_id}/report",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ReportRequestedOut,
    responses={403: {}, 404: {}, 409: {}, 429: {}},
)
def request_report(
    scan_id: uuid.UUID,
    current: CurrentSessionDep,
    db: DbDep,
    redis: RedisDep,
    limiter: LimiterDep,
) -> ReportRequestedOut:
    """Queue the report. Asking again is harmless: it answers with the state of the one report,
    and starts over only if the last try failed."""
    try:
        state = report_service.request_report(
            db, redis, limiter, user=current.user, scan_id=scan_id
        )
    except ScanNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=SCAN_NOT_FOUND) from None
    except report_service.NoResultError:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=NO_RESULT) from None
    return ReportRequestedOut(status=state)


@router.get("/{scan_id}/report", response_model=ReportOut, responses={403: {}, 404: {}, 500: {}})
def get_report(
    scan_id: uuid.UUID,
    current: CurrentSessionDep,
    db: DbDep,
    store: FileStoreDep,
    vault: PatientVaultDep,
    reviews: ReviewVaultDep,
    tz: TimeZoneName = None,
) -> ReportOut:
    """The report with one check per sentence. Poll while the status is queued or processing."""
    with report_errors(scan_id):
        opened = report_service.open_own_report(
            db, store, vault, reviews, user=current.user, scan_id=scan_id
        )
    return report_out(opened, zone_of(tz))


class PdfResponse(Response):
    media_type = "application/pdf"


@router.get(
    "/{scan_id}/report/pdf",
    response_class=PdfResponse,
    responses={403: {}, 404: {}, 409: {}, 429: {}, 500: {}},
)
def get_report_pdf(
    scan_id: uuid.UUID,
    current: CurrentSessionDep,
    db: DbDep,
    limiter: LimiterDep,
    store: FileStoreDep,
    vault: PatientVaultDep,
    reviews: ReviewVaultDep,
    tz: TimeZoneName = None,
) -> Response:
    """The finished report as a PDF, made for this request and never stored."""
    with report_errors(scan_id):
        opened = report_service.open_own_report_for_pdf(
            db, store, vault, reviews, limiter, user=current.user, scan_id=scan_id
        )
    # The name holds a random id only, nothing about the patient or the file that was uploaded.
    name = f"neuroscanai-report-{scan_id.hex[:8]}.pdf"
    shown = report_out(opened, zone_of(tz))
    picture = picture_for_pdf(db, store, opened.scan, opened.analysis)
    return PdfResponse(
        render_pdf(shown, scan_id=scan_id, picture=picture),
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
