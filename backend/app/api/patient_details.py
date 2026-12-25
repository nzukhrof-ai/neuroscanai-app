"""/scans/{id}/patient-details: who the patient is, for the header of the report (D207).

Sent on their own, after the scan was accepted, never with the file. Only the owner of the scan can
read or change them. No reply or log line of an error repeats a value.
"""

import logging
import uuid

from fastapi import APIRouter, HTTPException, status

from app.api.deps import CurrentSessionDep, DbDep, LimiterDep, PatientVaultDep
from app.api.quiet import quiet_route
from app.api.scans import SCAN_NOT_FOUND
from app.core.crypto import DecryptionError
from app.schemas.patient_details import FIELD_ERRORS, NOT_VALID, PatientDetails
from app.services import patient_details as service
from app.services.scans import ScanNotFoundError

logger = logging.getLogger(__name__)

UNREADABLE = "The stored patient details could not be read. Enter them again."

router = APIRouter(
    prefix="/scans",
    tags=["patient details"],
    route_class=quiet_route(FIELD_ERRORS, NOT_VALID),
)


@router.get(
    "/{scan_id}/patient-details",
    response_model=PatientDetails,
    responses={403: {}, 404: {}, 500: {}},
)
def get_patient_details(
    scan_id: uuid.UUID, current: CurrentSessionDep, db: DbDep, vault: PatientVaultDep
) -> PatientDetails:
    """For the form. Every field is null when nothing is stored."""
    try:
        return service.read_own(db, vault, user=current.user, scan_id=scan_id)
    except ScanNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=SCAN_NOT_FOUND) from None
    except DecryptionError:
        logger.error("scan %s: the patient details failed their check", scan_id)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, detail=UNREADABLE) from None


@router.put(
    "/{scan_id}/patient-details",
    response_model=PatientDetails,
    responses={403: {}, 404: {}, 422: {}, 429: {}},
)
def put_patient_details(
    scan_id: uuid.UUID,
    details: PatientDetails,
    current: CurrentSessionDep,
    db: DbDep,
    vault: PatientVaultDep,
    limiter: LimiterDep,
) -> PatientDetails:
    """Replaces all of them; a field that is left out is emptied. Works in every state
    of the scan."""
    try:
        return service.save_own(
            db, vault, limiter, user=current.user, scan_id=scan_id, details=details
        )
    except ScanNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=SCAN_NOT_FOUND) from None


@router.delete(
    "/{scan_id}/patient-details",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={403: {}, 404: {}, 429: {}},
)
def delete_patient_details(
    scan_id: uuid.UUID, current: CurrentSessionDep, db: DbDep, limiter: LimiterDep
) -> None:
    """The scan and its report stay."""
    try:
        service.delete_own(db, limiter, user=current.user, scan_id=scan_id)
    except ScanNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=SCAN_NOT_FOUND) from None
