"""/scans/{id}/report: ask for the report about a finished scan, and read it."""

import logging
import uuid

from fastapi import APIRouter, HTTPException, status

from app.api.deps import CurrentSessionDep, DbDep, FileStoreDep, LimiterDep, RedisDep
from app.api.scans import SCAN_NOT_FOUND
from app.core.crypto import DecryptionError
from app.schemas.reports import ReportOut, ReportRequestedOut, report_out
from app.services import reports as report_service
from app.services.scans import ScanNotFoundError
from app.services.storage import FileTooLargeError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/scans", tags=["reports"])

NO_RESULT = "There is no result to write a report about."
NO_REPORT = "There is no report for this scan."
REPORT_UNREADABLE = "The stored report could not be read."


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
    scan_id: uuid.UUID, current: CurrentSessionDep, db: DbDep, store: FileStoreDep
) -> ReportOut:
    """The report with one check per sentence. Poll while the status is queued or processing."""
    try:
        opened = report_service.open_own_report(db, store, user=current.user, scan_id=scan_id)
    except ScanNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=SCAN_NOT_FOUND) from None
    except report_service.ReportNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=NO_REPORT) from None
    except (DecryptionError, FileTooLargeError, OSError, ValueError):
        logger.error("scan %s: the stored report is missing or failed its check", scan_id)
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, detail=REPORT_UNREADABLE
        ) from None
    return report_out(opened)
