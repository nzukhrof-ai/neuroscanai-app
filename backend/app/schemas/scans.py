"""Response bodies for /scans. Texts follow DESIGN.md: plain, short, say what to do."""

import json
import math
import uuid
from datetime import date as Date  # noqa: N812  # a field below is called "date"
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.inference.contract import FactsCard, TumorLabel
from app.inference.real2d.presence import Presence
from app.inference.registry import is_mock
from app.models import (
    Analysis,
    InputType,
    MriSequence,
    ReportRecord,
    ReportStatus,
    Scan,
    ScanStatus,
    T2State,
    UploadFormat,
)
from app.services.series import SeriesList
from app.worker.errors import ErrorCode

# CLAUDE.md: on every result and report.
DISCLAIMER = "Decision support only. Not a diagnosis. Review by a qualified specialist is required."
UNCERTAIN_NOTICE = "Uncertain — specialist review recommended"
BURNED_IN_NOTICE = (
    "Images of this type often have names or dates burned into the pixels. "
    "Check the image before sharing it."
)
ORIENTATION_NOTICE = "This file does not record its orientation, so location cannot be verified."
STUDY_MATCH_NOTICE = (
    "These files do not record the patient or the study, so it could not be checked that the T1C "
    "and the T2 belong to the same examination."
)
# Why a 2D result is uncertain when the reason is not a low confidence (D187; the page and the
# report say it), by the result of the cross-check (app/inference/real2d/presence.py).
UNCERTAIN_REASONS = {
    Presence.NOT_OUTLINED.value: (
        "A tumor is suspected but could not be outlined, so its type cannot be determined."
    ),
    Presence.CHECKS_DISAGREE.value: (
        "The two checks disagree: the check of the whole image found no tumor, but an area was "
        "outlined as one."
    ),
}
# The same for an image that does not look like the axial slices, by what it looks like (D258,
# app/inference/real2d/canonical.py View; only with ROBUST_2D_PREPROCESS=on).
NOT_AXIAL = "This image does not look like an axial slice (seen from above), so it is less certain."
VIEW_REASONS = {
    "side": NOT_AXIAL,
    "front": NOT_AXIAL,
    "unknown": "No head could be made out clearly in this image, so the result is less certain.",
}
# The headline of a result whose two checks disagree, instead of a type and a confidence (D191; the
# owner's words). The fixed report sentences say the same (app/reports/mock.py).
CHECKS_DISAGREE_HEADLINE = "Checks disagree: possible abnormal area. Specialist review required."
# Shown on every result and report while the stand-in checker runs (owner's words).
TEST_BANNER = "Test version — report checking is simulated"
T2_NOTICE = "T2 is empty or missing; the outline may be less accurate."  # the owner's words, D181
STUDY_WAIT_MINUTES = 30  # app/worker/sweep.py STUDY_WAIT
SERIES_WAIT_MINUTES = 45  # app/worker/sweep.py SERIES_WAIT

# Fixed error codes set by the worker (app/worker/errors.py) and what the user is told. Nothing
# from the file itself is ever shown. A test checks every code has a text.
ERROR_MESSAGES: dict[str, str] = {
    ErrorCode.UNREADABLE: (
        "The file could not be read. It may be damaged. Export it again and upload."
    ),
    ErrorCode.COMPRESSED_UNREADABLE: (
        "The compressed images of this series could not be read. They may be damaged. Export the "
        "series again, uncompressed if possible."
    ),
    ErrorCode.TIMEOUT: "Reading the file took too long. Try again, or upload a smaller series.",
    ErrorCode.WORKER_FAILED: "The scan could not be processed. Upload it again.",
    ErrorCode.EXPIRED: "The scan waited too long to be processed and was deleted. Upload it again.",
    ErrorCode.INTERRUPTED: "Processing stopped before it finished. Upload the scan again.",
    ErrorCode.ANALYSIS_FAILED: "The analysis could not be completed. Upload the scan again.",
    ErrorCode.STUDY_INCOMPLETE: (
        f"The T2 file did not arrive within {STUDY_WAIT_MINUTES} minutes of the T1C, so the "
        "3D study was deleted. Start the 3D study again with both files."
    ),
    ErrorCode.SERIES_NOT_CHOSEN: (
        f"No series was chosen within {SERIES_WAIT_MINUTES} minutes of the upload, so the upload "
        "was deleted. Upload the study again."
    ),
    ErrorCode.MODEL_UNAVAILABLE: (
        "The analysis model is not available on this server. Ask the administrator to check the "
        "model files, then upload the scan again."
    ),
    ErrorCode.NOT_ENOUGH_MEMORY: (
        "The server did not have enough free memory to analyse this scan. Upload it again in a few "
        "minutes. If it happens again, tell the administrator."
    ),
    ErrorCode.BRAIN_NOT_FOUND: (
        "We could not find the whole brain in this scan, so it was not analysed. Check that both "
        "files show the complete head, then upload them again."
    ),
    ErrorCode.NOT_MRI: "This is not an MRI scan. Upload a brain MRI.",
    # Never "this is not a brain MRI": the real gatekeeper refuses about 0.8% of real brain scans.
    ErrorCode.NOT_BRAIN_MRI: (
        "We could not confirm this is a brain MRI. "
        "Check the file, or try another series from the same examination."
    ),
    ErrorCode.SKULL_STRIPPED: (  # the owner's words
        "This image appears skull-stripped. The 2D models were trained on images that include the "
        "skull. Please upload the 3D scan, or have a specialist review it."
    ),
    ErrorCode.NO_IMAGE_DATA: "The file holds no images. Upload the image files of the series.",
    ErrorCode.MULTIPLE_SERIES: "The zip holds more than one series. Upload one series at a time.",
    ErrorCode.IRREGULAR_SLICES: (
        "The slices of this series are missing, duplicated or unevenly spaced. "
        "Upload the complete series."
    ),
    ErrorCode.MULTIFRAME_DICOM: (
        "Multi-frame DICOM files are not supported yet. Export the series as single-frame files."
    ),
    ErrorCode.COMPRESSED_DICOM: (
        "This series uses a kind of compression that is not supported. Export it uncompressed, or "
        "as JPEG, JPEG-LS or JPEG 2000."
    ),
    ErrorCode.NOT_GRAYSCALE: "Colour DICOM images are not supported. Upload a greyscale MRI.",
    ErrorCode.UNSUPPORTED_SHAPE: "Only 2D images and 3D volumes are supported.",
    ErrorCode.IMAGE_TOO_LARGE: (
        "The image is larger than 8192 pixels on a side. Upload a smaller one."
    ),
    ErrorCode.VOLUME_TOO_LARGE: "The volume is too large to process. Upload a smaller series.",
    ErrorCode.TOO_LARGE_TO_PROCESS: "The scan is too large to process. Upload a smaller series.",
    ErrorCode.ARCHIVE_UNSAFE: (
        "The zip was refused: it uses unsafe paths, links, passwords, nested archives or extreme "
        "compression. Make a plain zip of the series and upload it."
    ),
    # One reason each, and what to do about it (D244).
    ErrorCode.ARCHIVE_PATHS: (
        "This zip holds file paths or links that lead outside it. Make a new zip of the series "
        "folder and upload it."
    ),
    ErrorCode.ARCHIVE_PASSWORD: "This zip has a password. Make a zip without one and upload it.",
    ErrorCode.ARCHIVE_NESTED: (
        "This zip holds another archive. Unpack the inner archive, then upload the series folder."
    ),
    ErrorCode.ARCHIVE_COMPRESSION: (
        "This file unpacks to far more than a scan of its size does. Export the series again and "
        "upload it."
    ),
    ErrorCode.SEVERAL_CASES: "This zip holds several cases. Upload one case folder at a time.",
    ErrorCode.ZIP_OF_NIFTI: (
        "This zip holds NIfTI files. Upload the case folder itself, or its T1C and T2 files."
    ),
    ErrorCode.ARCHIVE_TOO_LARGE: (
        "The archive unpacks to more than 1 GB or 2,000 files. Upload a smaller series."
    ),
    ErrorCode.NEEDS_T2: (
        "This is a 3D scan. A 3D analysis needs the T1C and the T2 of the same examination. "
        "Start a 3D study and upload both files."
    ),
    ErrorCode.NO_USABLE_SERIES: (
        "The upload does not hold the series a 3D study needs: an MRI T1C and T2, each with "
        "complete, evenly spaced slices. Upload the T1C and T2 of one examination."
    ),
    ErrorCode.TOO_MANY_SERIES: (
        "The upload holds more than 50 series. Upload one examination, or only its T1C and T2."
    ),
    ErrorCode.STUDY_NOT_3D: (
        "One of the files is a 2D image. A 3D study needs two 3D volumes: the T1C and the T2."
    ),
    ErrorCode.STUDY_MISMATCH: (
        "The T1C and T2 files record different patients or examinations. "
        "Upload two series from the same examination."
    ),
    ErrorCode.STUDY_SAME_IMAGE: (
        "The same series was uploaded as the T1C and as the T2. "
        "Upload the T2 series as the second file."
    ),
    ErrorCode.STUDY_DIFFERENT_GRID: (
        "The T1C and T2 are not on the same voxel grid (size, spacing, position or orientation "
        "differ). Upload co-registered files, for example BraTS-preprocessed NIfTI."
    ),
}
GENERIC_ERROR = "The scan could not be processed. Check the file and upload it again."


class ModelFileOut(BaseModel):
    """One model file that made a result (D157)."""

    model: str
    version: str
    file: str
    sha256: str


class GateOut(BaseModel):
    """The gatekeeper's answer: a brain MRI if probability >= threshold. For a 3D study the middle
    one of five slices, with a threshold of its own (D249)."""

    probability: float
    threshold: float


class SegmentationOut(BaseModel):
    """How the 3D segmentation ran (D176, D178): setting A on a GPU, B on the CPU."""

    setting: str
    description: str
    device: str
    # Set when the GPU ran out of memory and the scan was run once more on the CPU.
    note: str | None


class VolumesOut(BaseModel):
    """The 3D result's volumes (D171 answer 7): the facts card's volume_ml is the tumor core."""

    tumor_core_ml: float
    whole_tumor_ml: float


class ClassOut(BaseModel):
    """One class of the classifier with its probability (D175)."""

    label: TumorLabel
    probability: float


class AnalyzerOut(BaseModel):
    name: str
    mock: bool
    # The real models only (empty for the mock and in lists): every file used, and the
    # gatekeeper's probability, shown also when the scan was not accepted (D156).
    files: list[ModelFileOut] = []
    gate: GateOut | None = None
    # The real 3D models only (D178).
    segmentation: SegmentationOut | None = None
    volumes: VolumesOut | None = None
    # Every class of the classifier, most likely first (D175); empty when it did not run. Both
    # classifiers are calibrated (temperature-scaled, D153, D180); a 3D result from before D180
    # says false; null without a classifier.
    classes: list[ClassOut] = []
    calibrated: bool | None = None
    # Why a 3D result has no side and no regions, when that is not the missing orientation
    # (that one is orientation_warning).
    location_note: str | None = None
    # The real 2D models only (D186): how much of the image is outlined, in percent. Beside the
    # facts card, like the 3D volumes, so the report writer never sees it.
    outline_area_percent: float | None = None


class AnalyzersOut(BaseModel):
    """Which analyzer new uploads get, by kind of upload."""

    image_2d: AnalyzerOut
    volume_3d: AnalyzerOut


class _StoredLocation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    verified: bool
    reason: str | None = None


class _StoredClassifier(BaseModel):
    """Both store their temperature; the 3D models also say `calibrated` (false before D180)."""

    model_config = ConfigDict(extra="ignore")

    probabilities: dict[TumorLabel, float]
    temperature: float | None = None
    calibrated: bool | None = None


class _StoredPresence(BaseModel):
    """The 2D cross-check (D187). Only its result is read: cls4's own guess of the type, which is
    stored beside it, must never reach the API."""

    model_config = ConfigDict(extra="ignore")

    result: str


class _StoredOutline(BaseModel):
    model_config = ConfigDict(extra="ignore")

    area_percent: float


class StoredCanonical(BaseModel):
    """How a 2D image was brought into the training form (app/inference/real2d/canonical.py)."""

    model_config = ConfigDict(extra="ignore")

    view: str
    changed: bool
    turned_degrees: float = 0
    frame_removed: bool = False
    marks_removed: bool = False
    moved: bool = False
    brightness_scaled: bool = False


class ChecksDisagreeOut(BaseModel):
    """What the result page, the report and the PDF show instead of a type and a confidence."""

    headline: str
    resembles: str


class _StoredDetails(BaseModel):
    """analyses.model_details as written by app/inference/real2d/predict.py (presence and outline
    since D185) and app/inference/real3d/predict.py (gate since D249; segmentation, volumes,
    location)."""

    model_config = ConfigDict(extra="ignore")

    files: list[ModelFileOut]
    gate: GateOut | None = None
    segmentation: SegmentationOut | None = None
    volumes: VolumesOut | None = None
    classifier: _StoredClassifier | None = None
    location: _StoredLocation | None = None
    presence: _StoredPresence | None = None
    outline: _StoredOutline | None = None
    canonical: StoredCanonical | None = None  # since D258, with ROBUST_2D_PREPROCESS=on


def _stored_details(analysis: Analysis) -> _StoredDetails | None:
    if analysis.model_details is None:
        return None
    try:
        return _StoredDetails.model_validate(analysis.model_details)
    except ValidationError:
        return None  # written by this code, so not expected; the result itself is still valid


def uncertain_reason(analysis: Analysis | None) -> str | None:
    details = _stored_details(analysis) if analysis else None
    if details is None or details.presence is None:
        return None
    reason = UNCERTAIN_REASONS.get(details.presence.result)
    if reason is None and details.canonical is not None:
        reason = VIEW_REASONS.get(details.canonical.view)
    return reason


def canonical_of(analysis: Analysis) -> StoredCanonical | None:
    details = _stored_details(analysis)
    return details.canonical if details else None


def checks_disagree(analysis: Analysis | None) -> ChecksDisagreeOut | None:
    """Set when the whole image showed no tumor, but an area was outlined (D187, D191)."""
    details = _stored_details(analysis) if analysis else None
    if analysis is None or details is None or details.presence is None:
        return None
    if details.presence.result != Presence.CHECKS_DISAGREE.value:
        return None
    card = stored_card(analysis.facts)
    if card is None or card.tumor_type is None:
        return None
    return ChecksDisagreeOut(
        headline=CHECKS_DISAGREE_HEADLINE,
        resembles=f"Outline resembles: {card.tumor_type.label.value}",
    )


# Why a 3D tumor has no side and regions (app/inference/real3d/predict.py LocationReason).
NOT_ATLAS_GRID_NOTICE = (
    "Side and regions cannot be verified for this scan, because it is not aligned to the brain "
    "atlas the location check uses."
)
# Set by app/worker/process.py: the outline may be in the wrong place (D184).
NO_T2_LOCATION_NOTICE = (
    "Side and regions cannot be verified for this scan, because its T2 is empty or missing."
)
NOT_ALIGNED_NOTICE = (
    "Side and regions cannot be verified for this scan, because its position could not be matched "
    "to the brain atlas."
)
POSITION_NOT_EXACT_NOTICE = (
    "Side and regions cannot be verified for this scan. Its position can be matched to the brain "
    "atlas to within about 12 mm, and this tumor is too small or too close to a border for that."
)
LOCATION_NOTES = {
    "not_atlas_grid": NOT_ATLAS_GRID_NOTICE,
    "not_aligned": NOT_ALIGNED_NOTICE,
    "position_not_exact": POSITION_NOT_EXACT_NOTICE,
    "no_t2": NO_T2_LOCATION_NOTICE,
}
GPU_OUT_OF_MEMORY_NOTICE = (
    "The graphics card ran out of memory, so this scan was segmented once more on the processor."
)


def analyzer_out(analysis: Analysis) -> AnalyzerOut:
    out = AnalyzerOut(name=analysis.model_name, mock=is_mock(analysis.model_name))
    details = _stored_details(analysis)
    if details is None:
        return out
    location = details.location
    classifier = details.classifier
    classes: list[ClassOut] = []
    calibrated: bool | None = None
    if classifier is not None:
        # sorted() keeps the stored order of equal ones, like the models' own choice of the top.
        classes = [
            ClassOut(label=label, probability=probability)
            for label, probability in sorted(
                classifier.probabilities.items(), key=lambda item: -item[1]
            )
        ]
        calibrated = (
            classifier.temperature is not None
            if classifier.calibrated is None
            else classifier.calibrated
        )
    segmentation = details.segmentation
    if segmentation is not None and segmentation.note:
        segmentation = segmentation.model_copy(update={"note": GPU_OUT_OF_MEMORY_NOTICE})
    return out.model_copy(
        update={
            "files": details.files,
            "gate": details.gate,
            "segmentation": segmentation,
            "volumes": details.volumes,
            "classes": classes,
            "calibrated": calibrated,
            # Without a tumor a speck below the limit may be measured; it means nothing.
            "outline_area_percent": details.outline.area_percent
            if details.outline and analysis.facts.get("mask_file")
            else None,
            "location_note": LOCATION_NOTES.get(location.reason or "") if location else None,
        }
    )


def _calibrated_classes(analysis: Analysis) -> list[ClassOut]:
    """Best guess first; empty for a result whose percentages mean nothing (not calibrated)."""
    out = analyzer_out(analysis)
    return out.classes if out.calibrated else []


def runner_up(analysis: Analysis) -> ClassOut | None:
    """The second most likely type; None when every other type is below 1%, as the page says."""
    classes = _calibrated_classes(analysis)
    if len(classes) < 2 or whole_percent(classes[1].probability) < 1:
        return None
    return classes[1]


_IN_A_SENTENCE = {TumorLabel.PITUITARY: "pituitary tumor", TumorLabel.NO_TUMOR: "no tumor"}


def whole_percent(share: float) -> int:
    """Rounded down, like the page: 69.9% must not read as 70% beside "uncertain"."""
    return math.floor(share * 100 + 1e-6)


def uncertain_type_line(analysis: Analysis) -> str | None:
    """ "Most likely glioma (62%); meningioma also possible (30%). Uncertain ..." for the report and
    its PDF (D215), in the words of the result page (frontend/lib/results/texts.ts). None when the
    result is certain, has no type, or its two checks disagree (D191)."""
    card = stored_card(analysis.facts)
    classes = _calibrated_classes(analysis)
    kind = card.tumor_type if card else None
    if kind is None or not kind.uncertain or not classes or checks_disagree(analysis):
        return None
    if kind.label is TumorLabel.CANNOT_DETERMINE:
        return None
    first, second = classes[0], runner_up(analysis)

    def name(one: ClassOut) -> str:
        return _IN_A_SENTENCE.get(one.label, one.label.value)

    other = (
        f"{name(second)} also possible ({whole_percent(second.probability)}%)."
        if second
        else "every other type is below 1%."
    )
    best = f"Most likely {name(first)} ({whole_percent(first.probability)}%)"
    return f"{best}; {other} {UNCERTAIN_NOTICE}."


class ScanUploadedOut(BaseModel):
    scan_id: uuid.UUID
    status: ScanStatus


class StudyOut(BaseModel):
    """A 3D study (D177): its sequences, which it still waits for, and what could be checked."""

    sequences: list[MriSequence]  # only the T1C when the study was started without a T2
    waiting_for: list[MriSequence]
    wait_minutes: int  # from the T1C's upload; then the study is deleted
    # Set when the files could not show they are of the same patient and study (NIfTI).
    match_warning: str | None
    # Set when the study was analysed with an empty T2, or without one (D181).
    t2_warning: str | None


class ScanOut(BaseModel):
    id: uuid.UUID
    status: ScanStatus
    upload_format: UploadFormat
    input_type: InputType | None
    study: StudyOut | None  # null for a single upload
    burned_in_text_warning: str | None
    orientation_warning: str | None
    error: str | None
    # Set when the scan was refused but its image can still be looked at (D156, D188).
    refusal: Literal["not_brain_mri", "skull_stripped"] | None
    facts: FactsCard | None
    uncertain: str | None
    # Why, when it is not a low confidence (D187).
    uncertain_reason: str | None
    # When set, pages show this instead of the type and its confidence, which stay in `facts` for
    # the data export (D191).
    checks_disagree: ChecksDisagreeOut | None
    # Set while the report checker is a stand-in; shown on the page as it is.
    test_banner: str | None
    # The analyzer that made this result; null until there is one.
    analyzer: AnalyzerOut | None
    # The state of the report about this result; null until one is asked for.
    report: ReportStatus | None
    # While the scan is processing: the step it is at, in words (D178); null otherwise.
    progress: str | None = None
    # The same step as a code, for the Report trail page (D218): a key of PROGRESS_TEXT.
    step: str | None = None
    disclaimer: str = DISCLAIMER
    created_at: datetime
    finished_at: datetime | None


class ResultOut(BaseModel):
    """The part of the facts card a list needs."""

    label: TumorLabel
    # Null when the type cannot be determined (D186), and when the checks disagree (D191).
    confidence: float | None
    uncertain: bool
    checks_disagree: bool = False


class ScanListItem(BaseModel):
    id: uuid.UUID
    status: ScanStatus
    upload_format: UploadFormat
    input_type: InputType | None
    result: ResultOut | None  # null while running, and for a scan that was not accepted
    analyzer: AnalyzerOut | None
    report: ReportStatus | None
    patient_id: str | None = None  # only when asked for (?patient_ids=true), D208
    created_at: datetime
    finished_at: datetime | None


class ScanListOut(BaseModel):
    scans: list[ScanListItem]
    total: int
    next: str | None  # send it as `after` to get the next page; null on the last one


class ScanSummaryOut(BaseModel):
    analysed_since: int
    active: int
    uncertain: int
    # Finished reports without and with a valid approval (D231).
    to_review: int
    approved: int


class PatientShownOut(BaseModel):
    """What the dashboard shows of the patient (D231)."""

    name: str | None = None
    patient_id: str | None = None
    # The stored details are damaged: the page says so instead of "Not provided".
    unreadable: bool = False


class DashboardRowOut(BaseModel):
    scan: ScanListItem
    patient: PatientShownOut


class DashboardScanOut(BaseModel):
    scan: ScanOut
    patient: PatientShownOut


class DashboardOut(BaseModel):
    recent: list[DashboardRowOut]
    latest_3d: DashboardScanOut | None  # the newest finished one, also when it is not in `recent`


def error_message(code: str | None) -> str | None:
    if code is None:
        return None
    return ERROR_MESSAGES.get(code, GENERIC_ERROR)


def stored_card(facts: dict[str, Any] | None) -> FactsCard | None:
    """A facts card as read back from the database (JSONB), checked again against the contract.
    Validated from JSON text: strict mode accepts enum values as strings only in JSON mode."""
    return None if facts is None else FactsCard.model_validate_json(json.dumps(facts))


def is_uncertain(card: FactsCard | None) -> bool:
    return card is not None and card.tumor_type is not None and card.tumor_type.uncertain


def t2_warning(scan: Scan) -> str | None:
    """Shown on the result page, in the report and in its PDF (D181, D184)."""
    return T2_NOTICE if scan.study_t2 in (T2State.EMPTY, T2State.MISSING) else None


def study_out(scan: Scan) -> StudyOut | None:
    if not scan.study_3d:
        return None
    waiting = scan.status is ScanStatus.AWAITING_FILES
    return StudyOut(
        sequences=[MriSequence.T1C]
        if scan.study_t2 is T2State.MISSING
        else [MriSequence.T1C, MriSequence.T2],
        # The T1C starts a study, so a waiting study waits for its T2.
        waiting_for=[MriSequence.T2] if waiting else [],
        wait_minutes=STUDY_WAIT_MINUTES,
        match_warning=STUDY_MATCH_NOTICE if scan.study_match_checked is False else None,
        t2_warning=t2_warning(scan),
    )


def test_banner(checker: str | None = None) -> str | None:
    """While the checker is a stand-in: the one that checked a report, or a new report's."""
    from app.reports.registry import DEFAULT_CHECKER, checker_is_mock  # it imports this module

    return TEST_BANNER if checker_is_mock(checker or DEFAULT_CHECKER) else None


def _refusal(scan: Scan) -> Literal["not_brain_mri", "skull_stripped"] | None:
    if scan.status is not ScanStatus.REJECTED:
        return None
    if scan.error_code == ErrorCode.NOT_BRAIN_MRI:
        return "not_brain_mri"
    return "skull_stripped" if scan.error_code == ErrorCode.SKULL_STRIPPED else None


def scan_out(scan: Scan, analysis: Analysis | None, report: ReportRecord | None) -> ScanOut:
    """A scan with its result and everything that must be said next to it. The API and the data
    export both use this, so they say the same."""
    facts = stored_card(analysis.facts if analysis else None)
    return ScanOut(
        id=scan.id,
        status=scan.status,
        upload_format=scan.upload_format,
        input_type=scan.input_type,
        study=study_out(scan),
        burned_in_text_warning=BURNED_IN_NOTICE if scan.burned_in_text_warning else None,
        orientation_warning=ORIENTATION_NOTICE if scan.orientation_missing else None,
        error=error_message(scan.error_code),
        refusal=_refusal(scan),
        facts=facts,
        uncertain=UNCERTAIN_NOTICE if is_uncertain(facts) else None,
        uncertain_reason=uncertain_reason(analysis) if is_uncertain(facts) else None,
        checks_disagree=checks_disagree(analysis),
        test_banner=test_banner(),
        analyzer=analyzer_out(analysis) if analysis else None,
        report=report.status if report else None,
        progress=progress_text(scan),
        step=scan.progress_step if progress_text(scan) else None,
        created_at=scan.created_at,
        finished_at=scan.finished_at,
    )


# The steps of a scan the page shows (app/worker/process.py, app/inference/real3d/predict.py).
PROGRESS_TEXT = {
    "checking_files": "Checking the files",
    "segmenting": "Segmenting: outlining the tumor",
    "classifying": "Classifying the tumor type",
    "measuring": "Measuring side, regions and volume",
}


def progress_text(scan: Scan) -> str | None:
    if scan.status is not ScanStatus.PROCESSING or scan.progress_step is None:
        return None
    return PROGRESS_TEXT.get(scan.progress_step)


# Why a series on the list cannot be chosen (D227).
SERIES_PROBLEMS: dict[str, str] = {
    ErrorCode.NOT_MRI: "Not an MRI series",
    ErrorCode.STUDY_NOT_3D: "Only one image, not a 3D series",
    ErrorCode.IRREGULAR_SLICES: "Slices are missing, duplicated or unevenly spaced",
    ErrorCode.MULTIFRAME_DICOM: "Multi-frame DICOM is not supported",
    ErrorCode.COMPRESSED_DICOM: "This kind of compression is not supported",
    ErrorCode.NOT_GRAYSCALE: "Colour images are not supported",
    ErrorCode.VOLUME_TOO_LARGE: "Too large",
}
SERIES_UNREADABLE = "The images could not be read"


class SeriesOut(BaseModel):
    number: int
    description: str | None  # null when there is none, or when it could name the patient
    modality: str | None
    images: int
    date: Date | None
    roles: list[MriSequence]  # what it can be chosen as; empty when it cannot be chosen
    problem: str | None  # why not
    has_preview: bool


class SeriesListOut(BaseModel):
    choose: list[MriSequence]  # one series is needed for each
    series: list[SeriesOut]
    expires_at: datetime  # then the upload is deleted


class SeriesChoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    t1c: int | None = Field(default=None, ge=1)
    t2: int | None = Field(default=None, ge=1)


def series_list_out(scan: Scan, listed: SeriesList) -> SeriesListOut:
    return SeriesListOut(
        choose=listed.roles,
        series=[
            SeriesOut(
                number=one.info.number,
                description=one.info.description,
                modality=one.info.modality,
                images=one.info.images,
                date=Date.fromisoformat(one.info.date) if one.info.date else None,
                roles=list(one.roles) if one.info.problem is None else [],
                problem=SERIES_PROBLEMS.get(one.info.problem, SERIES_UNREADABLE)
                if one.info.problem
                else None,
                has_preview=one.preview is not None,
            )
            for one in listed.series
        ],
        expires_at=scan.created_at + timedelta(minutes=SERIES_WAIT_MINUTES),
    )
