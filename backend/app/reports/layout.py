"""The report as it is shown: the sections of a radiology report, in one place, so the page and the
PDF cannot differ (D205).

Findings and impression are the stored sentences with the checker's result. Everything else here is
written by the app from the upload: it is not checked and has no status. Comparison, background and
sources are not part of the shown report; background and sources stay stored with it.
"""

from collections.abc import Sequence
from datetime import datetime, tzinfo

from pydantic import BaseModel

from app.core.local_time import moment_text
from app.models import InputType, Scan, T2State
from app.reports.wording import ShownCheck
from app.schemas.scans import t2_warning

NOT_RECORDED = "Not recorded"
NOT_PROVIDED = "Not provided"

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
LIMITATION_AI = "This is an AI-generated draft for decision support."

_T1C = "post-contrast T1 (T1C)"


class HeaderField(BaseModel):
    label: str
    value: str


class ShownSentence(BaseModel):
    text: str
    check: ShownCheck | None  # null: a fixed line of the app, which is not checked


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


def limitations(scan: Scan, location_reason: str | None) -> list[str]:
    """`location_reason`: why the report names no side or region, when that is not the 2D image."""
    lines = [
        LIMITATION_2D if scan.input_type is InputType.IMAGE_2D else None,
        t2_warning(scan),
        location_reason,
        LIMITATION_AI,
    ]
    return [line for line in lines if line]


def _header(finished_at: datetime | None, zone: tzinfo) -> list[HeaderField]:
    written = moment_text(finished_at, zone) if finished_at else NOT_RECORDED
    return [
        HeaderField(label="Patient name", value=NOT_RECORDED),
        HeaderField(label="Patient ID", value=NOT_RECORDED),
        HeaderField(label="Age", value=NOT_RECORDED),
        HeaderField(label="Sex", value=NOT_RECORDED),
        HeaderField(label="Referring doctor", value=NOT_RECORDED),
        HeaderField(label="Exam date", value=NOT_RECORDED),
        HeaderField(label="Report date", value=written),
    ]


def _lines(sentences: Sequence[str], checks: Sequence[ShownCheck]) -> list[ShownSentence]:
    return [ShownSentence(text=s, check=c) for s, c in zip(sentences, checks, strict=True)]


def report_document(
    scan: Scan,
    *,
    findings: tuple[Sequence[str], Sequence[ShownCheck]],
    impression: tuple[Sequence[str], Sequence[ShownCheck]],
    location_reason: str | None,
    finished_at: datetime | None,
    zone: tzinfo,
) -> ReportDocument:
    closing = ShownSentence(text=SPECIALIST_LINE, check=None)
    return ReportDocument(
        header=_header(finished_at, zone),
        examination=examination(scan),
        technique=technique(scan),
        indication=NOT_PROVIDED,
        findings=_lines(*findings),
        impression=[*(s for s in _lines(*impression) if s.text not in CLOSING_SENTENCES), closing],
        limitations=limitations(scan, location_reason),
    )
