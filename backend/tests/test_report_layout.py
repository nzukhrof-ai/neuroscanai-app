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
    NOTE_2D,
    NOTE_2D_NO_TYPE,
    SAID_BY_THE_2D_NOTE,
    SPECIALIST_LINE,
    ReportDocument,
)
from app.reports.llm_writer import NO_TUMOR_IMPRESSION
from app.reports.mock import DISAGREE_IMPRESSION, SPECIALIST, disagree_report
from app.reports.review import CURRENT_WORDING, FIRST_WORDING, current_sentences, one_full_stop
from app.schemas.patient_details import PatientDetails
from app.schemas.reports import ReportOut
from app.schemas.scans import DISCLAIMER, NO_T2_LOCATION_NOTICE, ORIENTATION_NOTICE, T2_NOTICE
from tests.make_report_samples import SCAN_ID, checked, mock_report, opened
from tests.test_reports import card, disagree_card, sound_card, suspected_card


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
    # A 2D image has its note in the findings instead (D236).
    assert shown(facts=card(input_type=InputType.IMAGE_2D)) == [LIMITATION_AI]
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


@pytest.mark.parametrize(
    ("facts", "presence", "note"),
    [
        (card(input_type=InputType.IMAGE_2D), None, NOTE_2D),
        (card(input_type=InputType.IMAGE_2D, confidence=0.6), None, NOTE_2D),
        (suspected_card(), None, NOTE_2D_NO_TYPE),
        (disagree_card(), "checks_disagree", NOTE_2D_NO_TYPE),
    ],
    ids=["certain", "uncertain", "suspected", "disagree"],
)
def test_a_2d_report_has_one_true_note_instead_of_what_it_cannot_say(
    facts: Any, presence: str | None, note: str
) -> None:  # D236
    out = opened(facts, mock_report(facts), presence=presence)
    texts = [s.text for s in document(out).findings]
    assert texts[-1] == note and document(out).findings[-1].check is None
    assert len(texts) > 1 and not SAID_BY_THE_2D_NOTE & set(texts)
    assert ("tumor type is assessed" in note) is (note == NOTE_2D)


@pytest.mark.parametrize("input_type", list(InputType))
def test_without_a_tumor_nothing_is_said_about_a_place(input_type: InputType) -> None:  # D245
    facts = card(input_type=input_type, label=TumorLabel.NO_TUMOR)
    texts = " ".join(s.text for s in document(opened(facts, mock_report(facts))).findings)
    assert "No tumor" in texts
    assert not any(word in texts.lower() for word in ("side", "region", "volume", "2d image"))


def test_the_note_covers_what_every_writer_says_about_a_2d_image() -> None:
    from app.reports.llm_writer import NO_LOCATION_SENTENCE

    reports = [
        mock_report(card(input_type=InputType.IMAGE_2D)).report,
        mock_report(suspected_card()).report,
        disagree_report(disagree_card(), "m"),  # the sentences of every writer (D191)
    ]
    stored = {text for report in reports for text in report.findings if "cannot be" in text}
    assert stored | {NO_LOCATION_SENTENCE} == SAID_BY_THE_2D_NOTE


@pytest.mark.parametrize("typed", [True, False])
def test_the_second_wording_had_its_note_without_a_tumor_too(typed: bool) -> None:
    note = layout.note_2d(tumor_present=False, type_assessed=typed, wording=2)
    assert note is not None and note.endswith("need a 3D study or specialist review.")


def test_a_3d_report_keeps_its_sentence_about_the_location() -> None:
    unknown = card(hemisphere=Hemisphere.CANNOT_VERIFY)
    texts = [s.text for s in document(opened(unknown, mock_report(unknown))).findings]
    assert "The side and region of the tumor cannot be verified for this scan." in texts
    assert not {NOTE_2D, NOTE_2D_NO_TYPE} & set(texts)


@pytest.mark.parametrize(
    ("written", "shown"),
    [("a glioma..", "a glioma."), ("a glioma.", "a glioma."), ("and so on...", "and so on...")],
)
def test_two_full_stops_become_one(written: str, shown: str) -> None:
    assert one_full_stop(written) == shown


@pytest.mark.parametrize("wording", [FIRST_WORDING, 2, CURRENT_WORDING])
def test_an_approved_report_keeps_the_words_that_were_approved(wording: int) -> None:  # D236
    facts = card(input_type=InputType.IMAGE_2D)
    findings = ["It suggests a glioma..", "The volume cannot be measured on a 2D image."]
    report = Report(findings=findings, impression=["B."], sources=[], model="m")
    made = layout.report_document(
        Scan(input_type=InputType.IMAGE_2D),
        sentences=current_sentences(checked(facts, report)),
        location_reason=None,
        finished_at=None,
        zone=UTC,
        approved=True,
        wording=wording,
        type_assessed=True,
    )
    texts = [s.text for s in made.findings]
    if wording == FIRST_WORDING:
        assert texts == findings and LIMITATION_2D in made.limitations
    else:
        ending = " or specialist review." if wording == 2 else "."  # D245
        assert texts == ["It suggests a glioma.", NOTE_2D.removesuffix(".") + ending]
        assert LIMITATION_2D not in made.limitations
