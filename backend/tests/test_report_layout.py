"""The sections of the shown report (D205, D206): their order on the PDF, what the app writes for
each kind of upload, and limitations only where they apply."""

from datetime import UTC
from io import BytesIO
from typing import Any

import pytest
from pypdf import PdfReader

from app.inference.contract import Hemisphere, TumorLabel
from app.models import InputType, Scan, T2State
from app.rag.prompt import prompt_fingerprint
from app.reports import layout, pdf
from app.reports.contract import Report
from app.reports.layout import (
    LIMITATION_2D,
    LIMITATION_AI,
    NOT_RECORDED,
    SPECIALIST_LINE,
    ReportDocument,
)
from app.reports.llm_writer import NO_TUMOR_IMPRESSION
from app.reports.mock import DISAGREE_IMPRESSION, SPECIALIST
from app.schemas.patient_details import PatientDetails
from app.schemas.reports import ReportOut
from app.schemas.scans import DISCLAIMER, NO_T2_LOCATION_NOTICE, ORIENTATION_NOTICE, T2_NOTICE
from tests.make_report_samples import SCAN_ID, checked, mock_report, opened
from tests.test_reports import card, sound_card


def document(out: ReportOut) -> ReportDocument:
    assert out.document is not None
    return out.document


def pdf_text(out: ReportOut) -> str:
    reader = PdfReader(BytesIO(pdf.render_pdf(out, scan_id=SCAN_ID)))
    return " ".join(" ".join(page.extract_text().split()) for page in reader.pages)


def test_the_sections_are_in_the_order_of_a_radiology_report() -> None:
    out = opened(sound_card(), mock_report(sound_card()), study_t2=T2State.PRESENT)
    text = pdf_text(out)
    order = [
        "Patient name Not provided",
        "Patient ID Not provided",
        "Age Not provided",
        "Sex Not provided",
        "Referring doctor Not provided",
        "Exam date Not provided",
        "Report date",
        "Examination MRI brain, 3D: post-contrast T1 (T1C) and T2",
        "Technique The post-contrast T1 (T1C) and T2 volumes were analysed together.",
        "Clinical indication Not provided",
        "Findings A tumor is outlined",
        "Impression The result suggests",
        SPECIALIST_LINE,
        f"Limitations {LIMITATION_AI}",
        f"Disclaimer {DISCLAIMER}",
    ]
    places = [text.index(part) for part in order]
    assert places == sorted(places)
    assert "Comparison" not in text and "Clinical information" not in text


def test_the_patient_rows_are_always_there() -> None:
    """A row without a value says so, marked to be shown in grey (D224)."""
    rows = {
        row.label: row for row in document(opened(sound_card(), mock_report(sound_card()))).header
    }
    labels = ["Patient name", "Patient ID", "Age", "Sex", "Referring doctor", "Exam date"]
    assert list(rows) == [*labels, "Report date"]
    assert all(
        (rows[label].value, rows[label].missing) == ("Not provided", True) for label in labels
    )
    assert rows["Report date"].missing is False

    typed = PatientDetails(name="Not provided", age=0)  # the words typed by hand are a value
    rows = {
        row.label: row
        for row in document(opened(sound_card(), mock_report(sound_card()), patient=typed)).header
    }
    assert rows["Patient name"].missing is False
    assert (rows["Age"].value, rows["Age"].missing) == ("Under 1 year", False)
    assert rows["Patient ID"].missing is True


T1C = "MRI brain, 3D: post-contrast T1 (T1C)"


@pytest.mark.parametrize(
    ("scan", "examination", "technique"),
    [
        (
            {"input_type": InputType.IMAGE_2D},
            "MRI brain, single 2D image",
            "One 2D image was analysed.",
        ),
        (
            {"input_type": InputType.VOLUME_3D, "study_3d": True, "study_t2": T2State.PRESENT},
            f"{T1C} and T2",
            "The post-contrast T1 (T1C) and T2 volumes were analysed together.",
        ),
        (  # before migration 0010: every study had a T2
            {"input_type": InputType.VOLUME_3D, "study_3d": True},
            f"{T1C} and T2",
            "The post-contrast T1 (T1C) and T2 volumes were analysed together.",
        ),
        (
            {"input_type": InputType.VOLUME_3D, "study_3d": True, "study_t2": T2State.MISSING},
            T1C,
            "The post-contrast T1 (T1C) volume was analysed without a T2, because no T2 was "
            "uploaded.",
        ),
        (
            {"input_type": InputType.VOLUME_3D, "study_3d": True, "study_t2": T2State.EMPTY},
            T1C,
            "The post-contrast T1 (T1C) volume was analysed without a T2, because the uploaded T2 "
            "is empty.",
        ),
        (  # one 3D file, from before 3D studies: its sequence is never guessed
            {"input_type": InputType.VOLUME_3D, "study_3d": False},
            "MRI brain, 3D",
            "One 3D volume was analysed.",
        ),
        ({"input_type": None}, NOT_RECORDED, NOT_RECORDED),
    ],
)
def test_examination_and_technique_follow_the_upload(
    scan: dict[str, Any], examination: str, technique: str
) -> None:
    made = Scan(**scan)
    assert layout.examination(made) == examination
    assert layout.technique(made)[0] == technique
    if not made.study_3d:
        assert "T1" not in " ".join([layout.examination(made), *layout.technique(made)])


def test_limitations_only_where_they_apply() -> None:
    def shown(**how: Any) -> list[str]:
        facts = how.pop("facts", sound_card())
        return document(opened(facts, mock_report(facts), **how)).limitations

    unknown = card(hemisphere=Hemisphere.CANNOT_VERIFY)
    assert shown() == [LIMITATION_AI]
    assert shown(study_t2=T2State.PRESENT) == [LIMITATION_AI]
    assert shown(facts=card(input_type=InputType.IMAGE_2D)) == [LIMITATION_2D, LIMITATION_AI]
    assert shown(facts=unknown, study_t2=T2State.MISSING) == [
        T2_NOTICE,
        NO_T2_LOCATION_NOTICE,
        LIMITATION_AI,
    ]
    assert shown(facts=unknown, orientation_missing=True) == [ORIENTATION_NOTICE, LIMITATION_AI]
    no_tumor = card(label=TumorLabel.NO_TUMOR)
    assert shown(facts=no_tumor, orientation_missing=True) == [LIMITATION_AI]


@pytest.mark.parametrize(
    "closing", [SPECIALIST, NO_TUMOR_IMPRESSION[1], DISAGREE_IMPRESSION[1], SPECIALIST_LINE]
)
def test_the_impression_ends_with_the_one_fixed_line(closing: str) -> None:  # D206
    report = Report(findings=["A."], impression=["B.", closing], sources=[], model="m")
    out = opened(sound_card(), checked(sound_card(), report))
    assert out.report is not None
    assert out.report.impression == ["B.", closing]  # what is stored does not change
    assert [s.text for s in document(out).impression] == ["B.", SPECIALIST_LINE]


def test_sentences_keep_their_check_and_the_apps_line_has_none() -> None:
    out = opened(sound_card(), mock_report(sound_card()), zone=UTC)
    assert out.shown is not None
    shown = document(out)
    assert [s.check for s in shown.findings] == out.shown.findings
    assert shown.impression[0].check == out.shown.impression[0]
    assert shown.impression[-1].check is None


def test_the_prompt_did_not_change() -> None:
    assert prompt_fingerprint() == "52d919ef151c"
