"""The report as it is shown: the sections of a radiology report, in one place, so the page and the
PDF cannot differ (D205).

Findings and impression are the stored sentences with the checker's result. Everything else here is
written by the app from the upload: it is not checked and has no status. Comparison, background and
sources are not part of the shown report; background and sources stay stored with it.
"""

from datetime import datetime, tzinfo

from pydantic import BaseModel

from app.core.local_time import moment_text
from app.models import InputType, Scan, T2State
from app.reports.review import CURRENT_WORDING, CurrentSentence, Section, one_full_stop
from app.reports.wording import ShownCheck, shown_check
from app.schemas.patient_details import PatientDetails
from app.schemas.scans import t2_warning

NOT_RECORDED = "Not recorded"
NOT_PROVIDED = "Not provided"
UNREADABLE = "Could not be read"  # stored, but damaged: never shown as "not provided"

SPECIALIST_LINE = "Specialist review recommended."  # the owner's words, always the last line
# The app's earlier closing sentences (app/reports/mock.py, llm_writer.py). They say the same as the
# line above, so they are left out of what is shown; the stored report keeps them (D206).
CLOSING_SENTENCES = frozenset(
    {
        "Review by a qualified specialist is required.",
        "Specialist review is required.",
        "Specialist review required.",
        "Specialist review recommended.",
    }
)

LIMITATION_2D = "Side and region cannot be determined from a single 2D image."
# One note instead of those the writers put in every 2D report (D236). It says that the type is
# assessed only when the report gives one. Not without a tumor: then nothing needs a place (D245).
NOTE_2D = (
    "This is a single 2D image: the tumor type is assessed. Side, region and volume need a 3D "
    "study."
)
NOTE_2D_NO_TYPE = "This is a single 2D image. Side, region and volume need a 3D study."
_OR_REVIEW = " or specialist review."  # how both ended in the second wording (D236)
# What that note says too (app/reports/mock.py, llm_writer.py); the stored report keeps them.
SAID_BY_THE_2D_NOTE = frozenset(
    {
        "The side and region of the tumor cannot be verified for this scan.",
        "The side and region of the outlined area cannot be verified for this scan.",
        "The volume cannot be measured on a 2D image.",
    }
)
LIMITATION_AI = "This is an AI-generated draft for decision support."
LIMITATION_APPROVED = "This report was drafted by AI for decision support."  # approved (D213)

_T1C = "post-contrast T1 (T1C)"


class HeaderField(BaseModel):
    label: str
    value: str
    missing: bool = False  # nothing was entered: shown in grey, never as an empty row (D224)


class SentencePlace(BaseModel):
    """Where a sentence is in the stored report; an edit names it by this."""

    section: Section
    index: int


class ShownSentence(BaseModel):
    text: str
    check: ShownCheck | None  # null: a fixed line of the app, which is not checked
    place: SentencePlace | None = None  # null: a fixed line of the app, which cannot be edited
    edited: bool = False  # the clinician's words, not the AI's (D212)


class ReportDocument(BaseModel):
    """What the page and the PDF show, in this order; the disclaimer follows it."""

    header: list[HeaderField]
    examination: str
    technique: list[str]
    indication: str
    findings: list[ShownSentence]
    impression: list[ShownSentence]
    limitations: list[str]


def _has_t2(scan: Scan) -> bool:
    # Studies from before migration 0010 have no state; they all had a T2 (D181).
    return scan.study_t2 not in (T2State.EMPTY, T2State.MISSING)


def examination(scan: Scan) -> str:
    if scan.input_type is InputType.IMAGE_2D:
        return "MRI brain, single 2D image"
    if scan.input_type is not InputType.VOLUME_3D:
        return NOT_RECORDED
    if not scan.study_3d:  # one 3D file, from before 3D studies: nobody said which sequence it is
        return "MRI brain, 3D"
    return f"MRI brain, 3D: {_T1C} and T2" if _has_t2(scan) else f"MRI brain, 3D: {_T1C}"


def technique(scan: Scan) -> list[str]:
    if scan.input_type is InputType.IMAGE_2D:
        return ["One 2D image was analysed.", "Its MRI sequence is not recorded."]
    if scan.input_type is not InputType.VOLUME_3D:
        return [NOT_RECORDED]
    if not scan.study_3d:
        return ["One 3D volume was analysed.", "Its MRI sequence is not recorded."]
    if _has_t2(scan):
        return [
            f"The {_T1C} and T2 volumes were analysed together.",
            "The sequences are as labelled at upload.",
        ]
    why = "the uploaded T2 is empty" if scan.study_t2 is T2State.EMPTY else "no T2 was uploaded"
    return [
        f"The {_T1C} volume was analysed without a T2, because {why}.",
        "The sequence is as labelled at upload.",
    ]


def limitations(
    scan: Scan,
    location_reason: str | None,
    *,
    approved: bool = False,
    wording: int = CURRENT_WORDING,
) -> list[str]:
    """`location_reason`: why the report names no side or region, when that is not the 2D image."""
    old_2d = scan.input_type is InputType.IMAGE_2D and wording < 2  # now a note in the findings
    lines = [
        LIMITATION_2D if old_2d else None,
        t2_warning(scan),
        location_reason,
        LIMITATION_APPROVED if approved else LIMITATION_AI,
    ]
    return [line for line in lines if line]


def _age(years: int | None) -> str | None:
    if years is None:
        return None
    return "Under 1 year" if years == 0 else f"{years} year{'' if years == 1 else 's'}"


def _header(
    patient: PatientDetails, unreadable: bool, finished_at: datetime | None, zone: tzinfo
) -> list[HeaderField]:
    """Every row is always there, also without a value (D224)."""
    empty = UNREADABLE if unreadable else NOT_PROVIDED
    day = patient.exam_date
    fields: list[tuple[str, str | None]] = [
        ("Patient name", patient.name),
        ("Patient ID", patient.patient_id),
        ("Age", _age(patient.age)),
        ("Sex", patient.sex.capitalize() if patient.sex else None),
        ("Referring doctor", patient.referring_doctor),
        # Never the upload date in its place: that is another day (D210).
        ("Exam date", f"{day.day} {day:%B %Y}" if day else None),
    ]
    written = moment_text(finished_at, zone) if finished_at else NOT_RECORDED
    return [
        *(
            HeaderField(label=label, value=value or empty, missing=not value and not unreadable)
            for label, value in fields
        ),
        HeaderField(label="Report date", value=written),
    ]


def _shown(
    sentences: list[CurrentSentence],
    section: Section,
    *,
    left_out: frozenset[str] = frozenset(),
    tidy: bool = True,
) -> list[ShownSentence]:
    """Without the app's old closing lines and without what the clinician removed. A sentence the
    clinician changed is always shown."""
    return [
        ShownSentence(
            text=one_full_stop(s.text) if tidy and not s.changed else s.text,
            check=shown_check(s.text, s.check),
            place=SentencePlace(section=s.section, index=s.index),
            edited=s.changed,
        )
        for s in sentences
        if s.section == section
        and s.text is not None
        and s.check is not None
        and s.original not in CLOSING_SENTENCES
        and (s.changed or s.original not in left_out)
    ]


def note_2d(*, tumor_present: bool, type_assessed: bool, wording: int) -> str | None:
    """The one line about what a single 2D image cannot give, in the words of `wording`."""
    note = NOTE_2D if type_assessed else NOTE_2D_NO_TYPE
    if wording < 3:
        return note.removesuffix(".") + _OR_REVIEW
    return note if tumor_present else None


def report_document(
    scan: Scan,
    *,
    sentences: list[CurrentSentence],
    location_reason: str | None,
    finished_at: datetime | None,
    zone: tzinfo,
    patient: PatientDetails | None = None,
    patient_unreadable: bool = False,
    approved: bool = False,
    wording: int = CURRENT_WORDING,
    type_assessed: bool = False,
    tumor_present: bool = True,
) -> ReportDocument:
    """`patient` comes in only here, when the report is shown: writing and checking it never have
    it (D207). `wording`: an approved report keeps the one that was approved (D236).
    `type_assessed`: the report gives a tumor type."""
    patient = patient or PatientDetails()
    closing = ShownSentence(text=SPECIALIST_LINE, check=None)
    tidy = wording >= 2
    findings = _shown(sentences, "findings", tidy=tidy)
    impression = _shown(sentences, "impression", tidy=tidy)
    if tidy and scan.input_type is InputType.IMAGE_2D:
        note = note_2d(tumor_present=tumor_present, type_assessed=type_assessed, wording=wording)
        findings = _shown(sentences, "findings", left_out=SAID_BY_THE_2D_NOTE)
        if note:
            findings.append(ShownSentence(text=note, check=None))
        impression = _shown(sentences, "impression", left_out=SAID_BY_THE_2D_NOTE)
    return ReportDocument(
        header=_header(patient, patient_unreadable, finished_at, zone),
        examination=examination(scan),
        technique=technique(scan),
        indication=patient.indication or (UNREADABLE if patient_unreadable else NOT_PROVIDED),
        findings=findings,
        impression=[*impression, closing],
        limitations=limitations(scan, location_reason, approved=approved, wording=wording),
    )
