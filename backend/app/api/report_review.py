"""/scans/{id}/report/trail, /edits and /approval: how a report was made, changing its sentences and
approving it (D211 to D214). Only the owner of the scan, with the clinician role."""

import uuid

from fastapi import APIRouter, HTTPException, Response, status

from app.api.deps import (
    CurrentSessionDep,
    DbDep,
    FileStoreDep,
    LimiterDep,
    PatientVaultDep,
    ReviewVaultDep,
)
from app.api.quiet import quiet_route
from app.api.reports import TimeZoneName, report_errors
from app.cgvm.atlas import ATLAS_DIR, MAP_FILE
from app.core import permissions
from app.core.local_time import zone_of
from app.core.permissions import Action
from app.reports.trail import trail_out
from app.schemas.review import (
    FIELD_ERRORS,
    NOT_VALID,
    ApprovalIn,
    ApprovalOut,
    EditIn,
    EditSavedOut,
    GoBackIn,
)
from app.schemas.trail import TrailOut
from app.services import report_review as service
from app.services import reports as report_service

CHANGED = "The report changed in another window. Reload the page."
NO_SENTENCE = "There is no such sentence in this report."
NOTHING_CHANGED = "The sentence was not changed."
LAST_SENTENCE = "Findings and impression each keep at least one sentence."
NO_PATIENT = "Add the patient's name and ID before approving."  # the owner's words (D224)
NOT_A_SENTENCE = "This sentence holds a number that cannot be read. Check it and try again."

router = APIRouter(
    prefix="/scans",
    tags=["report review"],
    route_class=quiet_route(FIELD_ERRORS, NOT_VALID),
)


class RegionMapResponse(Response):
    media_type = "application/gzip"


@router.get("/atlas-regions", response_class=RegionMapResponse, responses={403: {}})
def get_atlas_regions(current: CurrentSessionDep) -> Response:
    """The brain region map (NIfTI, .nii.gz), to colour a named region on a slice of the trail. It
    is the same file for everyone and holds nothing of any scan."""
    permissions.require(current.user, Action.VIEW_REPORT_TRAIL)
    return RegionMapResponse((ATLAS_DIR / MAP_FILE).read_bytes())


@router.get(
    "/{scan_id}/report/trail",
    response_model=TrailOut,
    responses={403: {}, 404: {}, 409: {}, 500: {}},
)
def get_report_trail(
    scan_id: uuid.UUID,
    current: CurrentSessionDep,
    db: DbDep,
    store: FileStoreDep,
    reviews: ReviewVaultDep,
    tz: TimeZoneName = None,
) -> TrailOut:
    with report_errors(scan_id):
        opened = report_service.open_own_report_for_trail(
            db, store, reviews, user=current.user, scan_id=scan_id
        )
        return trail_out(opened, zone_of(tz))


@router.post(
    "/{scan_id}/report/edits",
    response_model=EditSavedOut,
    responses={403: {}, 404: {}, 409: {}, 422: {}, 429: {}, 500: {}},
)
def edit_report(
    scan_id: uuid.UUID,
    edit: EditIn,
    current: CurrentSessionDep,
    db: DbDep,
    store: FileStoreDep,
    reviews: ReviewVaultDep,
    limiter: LimiterDep,
) -> EditSavedOut:
    """Change one sentence, or remove it with `text` null. The new sentence is checked first. With
    a warning nothing is saved until the same request comes with `confirm` true. Saving removes an
    approval. The AI's own text is never changed."""
    try:
        with report_errors(scan_id):
            outcome = service.save_edit(
                db,
                store,
                reviews,
                limiter,
                user=current.user,
                scan_id=scan_id,
                section=edit.section,
                index=edit.index,
                text=edit.text,
                version=edit.version,
                confirmed=edit.confirm,
            )
    except service.ReportChangedError:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=CHANGED) from None
    except service.LastSentenceError:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=LAST_SENTENCE) from None
    except service.SentenceNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=NO_SENTENCE) from None
    except service.NothingChangedError:
        raise HTTPException(422, detail=NOTHING_CHANGED) from None
    except service.NotASentenceError:
        raise HTTPException(422, detail=NOT_A_SENTENCE) from None
    return EditSavedOut(saved=outcome.saved, warnings=outcome.warnings)


@router.post(
    "/{scan_id}/report/approval",
    response_model=ApprovalOut,
    responses={403: {}, 404: {}, 409: {}, 422: {}, 429: {}, 500: {}},
)
def approve_report(
    scan_id: uuid.UUID,
    approval: ApprovalIn,
    current: CurrentSessionDep,
    db: DbDep,
    store: FileStoreDep,
    reviews: ReviewVaultDep,
    patients: PatientVaultDep,
    limiter: LimiterDep,
) -> ApprovalOut:
    """Approve the report as it reads now. Refused while the patient's name or ID is missing (D224).
    An edit, or a change of the patient details, removes the approval again. When a sentence the
    clinician changed contradicts the analysis on whether there is a tumor or on its type, nothing
    is approved until the same request comes with `confirm` true (D247)."""
    try:
        with report_errors(scan_id):
            warnings = service.approve(
                db,
                store,
                reviews,
                patients,
                limiter,
                user=current.user,
                scan_id=scan_id,
                name=approval.name,
                version=approval.version,
                confirmed=approval.confirm,
            )
    except service.ReportChangedError:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=CHANGED) from None
    except service.PatientNotIdentifiedError:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=NO_PATIENT) from None
    return ApprovalOut(approved=not warnings, warnings=warnings)


@router.post(
    "/{scan_id}/report/approval/went-back",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={403: {}, 404: {}, 409: {}, 422: {}, 429: {}, 500: {}},
)
def go_back_from_approval(
    scan_id: uuid.UUID,
    answer: GoBackIn,
    current: CurrentSessionDep,
    db: DbDep,
    store: FileStoreDep,
    reviews: ReviewVaultDep,
    limiter: LimiterDep,
) -> None:
    """The clinician read the warning before approving and chose not to approve (D247)."""
    try:
        with report_errors(scan_id):
            service.go_back(
                db,
                store,
                reviews,
                limiter,
                user=current.user,
                scan_id=scan_id,
                version=answer.version,
            )
    except service.ReportChangedError:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=CHANGED) from None
