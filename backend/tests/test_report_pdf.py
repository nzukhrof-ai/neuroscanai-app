"""The PDF: every notice it must carry, nothing it must not, and all text as plain text."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from pypdf import PdfReader
from reportlab.lib.units import mm

from app.cgvm.checker import CgvmReportChecker
from app.core.local_time import zone_of
from app.inference.contract import FactsCard, Hemisphere, TumorLabel
from app.models import InputType, T2State
from app.reports import pdf
from app.reports.build import build_report
from app.reports.contract import FallbackReason, Report
from app.reports.layout import CLOSING_SENTENCES, NOTE_2D
from app.reports.mock import MockReportChecker, MockReportWriter
from app.reports.picture import ReportPicture
from app.reports.review import DRAFT_BANNER, DRAFT_MARK
from app.schemas import reports as schemas
from app.schemas.reports import ModelOut, ReportOut
from app.schemas.scans import (
    DISCLAIMER,
    NO_T2_LOCATION_NOTICE,
    ORIENTATION_NOTICE,
    T2_NOTICE,
    TEST_BANNER,
    UNCERTAIN_NOTICE,
)
from tests.make_report_samples import (
    SAMPLE_PATIENT,
    SCAN_ID,
    checked,
    long_report,
    mock_report,
    opened,
    uncertain_fault_card,
)
from tests.test_reports import (
    card,
    disagree_card,
    fault_card,
    sound_card,
    suspected_card,
    unused_mask,
)


def read(out: ReportOut) -> PdfReader:
    return PdfReader(BytesIO(pdf.render_pdf(out, scan_id=SCAN_ID)))


def flat(text: str) -> str:
    """Line wraps are layout."""
    return " ".join(text.split())


def pages(out: ReportOut) -> list[str]:
    return [flat(page.extract_text()) for page in read(out).pages]


def text_of(out: ReportOut) -> str:
    return " ".join(pages(out))


def report_with(sentence: str, facts: FactsCard | None = None, **other: object) -> ReportOut:
    facts = facts or sound_card()
    values = {"findings": [sentence], "impression": ["Review."], "sources": [], "model": "m"}
    return opened(facts, checked(facts, Report.model_validate(values | other)))


def test_every_page_has_the_disclaimer_and_the_test_model_notice() -> None:
    facts = uncertain_fault_card()
    out = opened(facts, long_report(facts))
    assert out.test_model == (
        "Made with a test model: result, report text. It has no medical meaning."
    )
    assert out.test_banner == TEST_BANNER
    found = pages(out)
    assert len(found) >= 3
    for number, page in enumerate(found, start=1):
        assert DISCLAIMER in page
        assert out.test_model in page
        assert TEST_BANNER in page
        assert "mock-" not in page  # no model names (owner's rule)
        assert f"Page {number} of {len(found)}" in page


def approved(out: ReportOut) -> ReportOut:
    assert out.review is not None
    review = out.review.model_copy(update={"approved": True, "status": "Reviewed and approved"})
    return out.model_copy(update={"review": review, "draft_banner": None})


def test_only_an_approved_report_is_without_the_draft_marks() -> None:  # D246
    facts = uncertain_fault_card()
    draft = opened(facts, long_report(facts))
    found = pages(draft)
    assert len(found) >= 3 and all(DRAFT_MARK in page for page in found)
    assert found[0].index(DRAFT_BANNER) < found[0].index("Brain MRI analysis report")
    assert not any(DRAFT_BANNER in page for page in found[1:])

    text = text_of(approved(draft))
    assert DRAFT_MARK not in text and DRAFT_BANNER not in text
    # Whatever is not known to be approved is a draft.
    unknown = draft.model_copy(update={"review": None, "draft_banner": None})
    assert all(DRAFT_MARK in page for page in pages(unknown)) and DRAFT_BANNER in text_of(unknown)


def test_the_draft_mark_hides_no_text() -> None:
    facts = uncertain_fault_card()
    draft = opened(facts, long_report(facts))
    page = read(draft).pages[0]
    states = page["/Resources"]["/ExtGState"].get_object()  # type: ignore[index]
    assert min(state.get_object().get("/ca", 1) for state in states.values()) < 0.25


def test_no_test_model_notice_once_every_part_is_real() -> None:
    parts: list[tuple[str, ModelOut | None]] = [("result", ModelOut(name="real", mock=False))]
    assert schemas._test_model_notice(parts) is None
    notice = schemas._test_model_notice([*parts, ("report text", ModelOut(name="m-1", mock=True))])
    assert notice == "Made with a test model: report text. It has no medical meaning."

    out = opened(sound_card(), mock_report(sound_card()))
    out.test_model = None
    assert "test model" not in text_of(out)
    assert DISCLAIMER in text_of(out)


def test_the_report_date_is_in_the_readers_time_zone_and_says_which() -> None:
    finished = datetime(2026, 12, 25, 21, 5, tzinfo=UTC)
    facts = sound_card()
    for zone, words in (
        (zone_of("Asia/Karachi"), "26 December 2026, 02:05 (UTC+05:00)"),
        (zone_of("America/St_Johns"), "25 December 2026, 17:35 (UTC-03:30)"),
        (UTC, "25 December 2026, 21:05 (UTC)"),
    ):
        out = opened(facts, mock_report(facts), at=finished, zone=zone)
        assert f"Report date {words}" in text_of(out)


def test_the_reason_for_uncertain_is_at_the_top() -> None:
    facts = card(confidence=0.6)
    out = opened(facts, mock_report(facts))
    out.uncertain_reason = "The two checks disagree."
    first = pages(out)[0]
    assert first.index(UNCERTAIN_NOTICE) < first.index("The two checks disagree.")
    assert first.index("The two checks disagree.") < first.index("Examination")


def test_checks_that_disagree_are_the_headline_without_a_percentage() -> None:
    facts = disagree_card()
    stored = build_report(
        MockReportWriter(), MockReportChecker(), facts, unused_mask(), checks_disagree=True
    )
    out = opened(facts, stored, presence="checks_disagree")
    first = pages(out)[0]
    headline = "Checks disagree: possible abnormal area. Specialist review required."
    order = [headline, "Outline resembles: pituitary", UNCERTAIN_NOTICE, "Examination"]
    places = [first.index(text) for text in order]
    assert places == sorted(places)
    text = text_of(out)
    assert "%" not in text and "pituitary tumor" not in text.lower()


def test_uncertain_is_at_the_top() -> None:
    facts = card(confidence=0.6)
    first = pages(opened(facts, mock_report(facts)))[0]
    assert first.index(UNCERTAIN_NOTICE) < first.index("Examination")
    assert UNCERTAIN_NOTICE not in text_of(opened(sound_card(), mock_report(sound_card())))


@pytest.mark.parametrize("state", [T2State.EMPTY, T2State.MISSING])
def test_the_t2_warning_is_at_the_top(state: T2State) -> None:
    facts = card(hemisphere=Hemisphere.CANNOT_VERIFY)
    first = pages(opened(facts, mock_report(facts), study_t2=state))[0]
    assert first.index(T2_NOTICE) < first.index("Examination")
    text = text_of(opened(facts, mock_report(facts), study_t2=state))
    limits = text[text.index("Limitations") :]
    assert limits.index(T2_NOTICE) < limits.index(NO_T2_LOCATION_NOTICE)


def test_no_t2_warning_with_a_t2() -> None:
    facts = sound_card()
    assert T2_NOTICE not in text_of(opened(facts, mock_report(facts), study_t2=T2State.PRESENT))


def test_a_contradicted_sentence_stays_marked_with_a_warning_at_the_top() -> None:
    facts = fault_card()
    content = mock_report(facts)
    text = text_of(opened(facts, content))
    out_hint = schemas.CONTRADICTED_HINT
    warning = text.index("1 sentence in this report is contradicted by the tumor outline")
    assert warning < text.index(schemas.TEST_FAULT_NOTICE) < text.index("Examination")
    sentence, check = content.report.findings[0], content.checks.findings[0]
    assert check.status == "contradicted"
    after = text[text.index(sentence) :]
    assert after.index(check.evidence) < after.index(content.report.findings[1])
    assert out_hint in text
    assert "Location contradicted" in after[: after.index(content.report.findings[1])]


def test_no_warning_without_a_contradiction() -> None:
    text = text_of(opened(sound_card(), mock_report(sound_card())))
    assert "ontradicted" not in text
    assert "on purpose" not in text


def test_several_contradictions_are_counted() -> None:
    out = report_with("", card(), findings=["It is on the right.", "It measures 90 ml."])
    assert out.contradicted == "2 sentences in this report are contradicted by the tumor outline"
    assert out.contradicted in text_of(out)


def test_every_sentence_is_there_with_its_label_and_the_doubtful_ones_with_a_reason() -> None:
    facts = uncertain_fault_card()
    content = long_report(facts)
    out = opened(facts, content)
    text = text_of(out)
    assert out.shown is not None
    without_disclaimer = text.replace(DISCLAIMER, "")  # it holds one of the closing sentences
    everything = [*out.shown.findings, *out.shown.impression]
    assert {str(shown.status) for shown in everything} == {
        "verified",
        "contradicted",
        "cannot_verify",
        "no_location_claim",
    }
    for sentence, shown in zip(content.report.sentences(), everything, strict=True):
        assert (sentence in without_disclaimer) is (sentence not in CLOSING_SENTENCES)
        doubtful = shown.status in ("contradicted", "cannot_verify")
        assert (shown.reason is not None) is doubtful  # verified ones stay plain (D202)
        if shown.reason:
            assert shown.reason in text
    verified = sum(shown.status == "verified" for shown in everything)
    assert text.count("\N{CHECK MARK} Location verified") == verified > 0
    assert text.count("\N{CHECK MARK}") == verified
    assert not any(source in text for source in content.report.sources)  # stored, not shown
    assert schemas.VERIFIED_NOTE in text


def test_an_older_report_says_which_checker_and_a_new_one_does_not() -> None:  # D203
    old = opened(sound_card(), mock_report(sound_card()))
    assert old.checker_notice == "Checked by the earlier test checker."
    text = text_of(old)
    assert old.checker_notice in text and TEST_BANNER in text
    content = mock_report(sound_card()).model_copy(update={"checker": "cgvm-1"})
    new = opened(sound_card(), content)
    assert (new.checker_notice, new.test_banner) == (None, None)
    text = text_of(new)
    assert "test checker" not in text and TEST_BANNER not in text and "cgvm" not in text


@pytest.mark.parametrize(
    ("facts", "orientation_missing", "notice"),
    [
        (card(input_type=InputType.IMAGE_2D), False, NOTE_2D),
        (card(hemisphere=Hemisphere.CANNOT_VERIFY), True, ORIENTATION_NOTICE),
    ],
)
def test_the_reason_for_no_location_is_given(
    facts: FactsCard, orientation_missing: bool, notice: str
) -> None:
    out = opened(facts, mock_report(facts), orientation_missing=orientation_missing)
    assert notice in text_of(out)


def test_no_tumor() -> None:
    facts = card(label=TumorLabel.NO_TUMOR)
    assert "No tumor was found." in text_of(opened(facts, mock_report(facts)))


@pytest.mark.parametrize(
    "sentence",
    [
        '<img src="{image}" width="10" height="10"/> in the text',
        '<img src="http://127.0.0.1:9/x.png"/> in the text',
        '<a href="https://example.com">A link</a> & more',
        "<b>bold</b> &lt;i&gt; &#60; <br/> <para>",
        "An unclosed <font color='red' and a < b > c",
        "<onDraw name='x' label='y'/> <seq/> <greek>a</greek>",
    ],
)
def test_markup_is_printed_not_obeyed(sentence: str, tmp_path: Path) -> None:
    image = tmp_path / "image.png"
    image.write_bytes(b"not an image: opening it would fail the test")
    sentence = sentence.replace("{image}", image.as_posix())
    reader = read(report_with(sentence))
    # Long words may be split over lines, so spaces are ignored.
    printed = "".join("".join(page.extract_text().split()) for page in reader.pages)
    assert "".join(sentence.split()) in printed
    for page in reader.pages:
        assert "/Annots" not in page
        assert list(page.images) == []


def test_markup_in_the_other_texts_is_printed_too() -> None:
    out = report_with("A tumor is outlined on the left.", model="<b>m</b>")
    out.test_model = "Test <b>model</b>"
    assert out.document is not None and out.document.findings[0].check is not None
    out.document.findings[0].check.reason = "<i>why</i>"
    text = text_of(out)
    assert "Test <b>model</b>" in text
    assert "<i>why</i>" in text


def test_a_character_without_a_glyph_shows_its_code() -> None:
    assert "at least ≥ 3 cm³ [U+8166]" in text_of(report_with("at least ≥ 3 cm³ 腦"))


def test_the_longest_possible_report_fits() -> None:
    word = "Q" * 500
    out = report_with(word, findings=[word] * 30, impression=[word] * 10, sources=["s" * 128] * 50)
    printed = "".join("".join(page.split()) for page in pages(out))
    assert printed.count("Q") == 40 * 500


def test_no_images_no_scan_facts_beyond_the_report_and_neutral_metadata() -> None:
    reader = read(opened(fault_card(), mock_report(fault_card())))
    assert all(list(page.images) == [] for page in reader.pages)
    assert reader.metadata is not None
    assert reader.metadata.title == "Brain MRI analysis report"
    assert reader.metadata.author == "NeuroScanAI"
    assert "/EmbeddedFiles" not in str(reader.trailer["/Root"])


def test_an_unfinished_report_is_refused() -> None:
    out = opened(sound_card(), mock_report(sound_card()))
    out.document = None
    with pytest.raises(ValueError, match="only a finished report"):
        pdf.render_pdf(out, scan_id=SCAN_ID)


def test_reports_made_at_the_same_time_do_not_mix() -> None:
    """The web process makes several at once, in threads."""
    outs = [report_with(f"Only report {n} says this.", sources=[f"s{n}"] * 20) for n in range(24)]
    with ThreadPoolExecutor(8) as pool:
        texts = list(pool.map(text_of, outs))
    for n, text in enumerate(texts):
        assert re.findall(r"Only report (\d+) says", text) == [str(n)]


def test_the_claims_are_listed_when_a_doubtful_sentence_holds_several() -> None:
    sentence = "The mass is in the left frontal lobe, without extension into the insula."
    text = text_of(report_with(sentence, card()))
    after = text[text.index(sentence) :]
    assert '"left frontal lobe": location left, frontal lobe. Location verified.' in after
    assert '"insula": location insula, negated. Cannot verify.' in after
    assert "Claim:" not in text_of(report_with("The mass is in the insula.", card()))


def test_a_hedged_claim_says_so() -> None:
    text = text_of(report_with("The mass may cross the midline and measures 3.2 x 2.8 cm."))
    assert '"cross the midline": crosses the midline, hedged. Cannot verify.' in text
    # "and measures" starts a phrase of its own, so the hedge does not reach it.
    assert '"3.2 x 2.8 cm": largest diameter 32 mm. Cannot verify.' in text


# ---------------------------------------------------------------- background (D165)
BACKGROUND: dict[str, Any] = {
    "sources": ["chunk_0001", "chunk_0002", "other#1"],
    "background": [
        {"text": "Typically, gliomas show heterogeneous enhancement.", "source": "chunk_0001"},
        {"text": "In general, <b>bold</b> & signs stay text.", "source": "chunk_0002"},
    ],
    "source_details": [
        {"id": "chunk_0001", "title": "Glioma imaging review", "year": 2023, "page": 4},
        {"id": "chunk_0002", "title": "A <i>title</i> & more", "year": 2019, "page": 12},
    ],
}


def test_background_and_sources_are_stored_but_not_shown() -> None:  # D205
    out = report_with("A tumor is present.", **BACKGROUND)
    text = text_of(out)
    assert out.report is not None and out.document is not None
    assert len(out.report.background) == 2 and out.report.sources == BACKGROUND["sources"]
    for hidden in ("Background", "Sources", "Comparison", "Typically", "Glioma imaging review"):
        assert hidden not in text
        assert hidden not in out.document.model_dump_json()
    assert "chunk_0001" not in text and "other#1" not in text


def test_a_fallback_report_says_so_and_is_not_called_a_test_model() -> None:
    facts = sound_card()
    content = mock_report(facts).model_copy(update={"fallback": FallbackReason.MODEL_UNAVAILABLE})
    out = opened(facts, content)
    assert out.fallback == schemas.FALLBACK_NOTICE
    assert out.test_model is not None and "report text" not in out.test_model
    text = text_of(out)
    assert "Written without the language model" in text and schemas.FALLBACK_NOTICE in text
    assert schemas.FALLBACK_NOTICE not in text_of(opened(facts, mock_report(facts)))


def two_d_reports() -> dict[str, ReportOut]:
    """Every kind of 2D result (D155, D186, D191), as the real checker and patient details leave it,
    each with the notice about fixed sentences."""
    cards = {
        "certain": card(input_type=InputType.IMAGE_2D),
        "uncertain": card(input_type=InputType.IMAGE_2D, confidence=0.6),
        "suspected": suspected_card(),
        "disagree": disagree_card(),
        "no tumor": card(input_type=InputType.IMAGE_2D, label=TumorLabel.NO_TUMOR),
    }
    made = {}
    for name, facts in cards.items():
        disagree = name == "disagree"
        content = build_report(
            MockReportWriter(), CgvmReportChecker(), facts, None, checks_disagree=disagree
        ).model_copy(update={"fallback": FallbackReason.MODEL_UNAVAILABLE})
        made[name] = opened(
            facts,
            content,
            patient=SAMPLE_PATIENT,
            presence="checks_disagree" if disagree else None,
        )
    return made


@pytest.mark.parametrize("name", ["certain", "uncertain", "suspected", "disagree", "no tumor"])
def test_a_2d_report_is_one_page_without_a_column_of_dashes(name: str) -> None:  # D236
    out = two_d_reports()[name]
    (page,) = pages(out)
    assert "\N{EN DASH}" not in page
    assert out.verified_note not in page  # there is no mark to explain
    assert DISCLAIMER in page and schemas.FALLBACK_NOTICE in page
    assert "Patient ID TEST-0001" in page and "Referring doctor Dr. Example" in page


def test_a_3d_report_keeps_its_marks_and_their_note() -> None:
    out = opened(sound_card(), mock_report(sound_card()))
    text = text_of(out)
    assert "Location verified" in text and flat(out.verified_note) in text


def test_a_long_2d_text_goes_on_to_a_second_page_and_nothing_is_cut() -> None:
    facts = card(input_type=InputType.IMAGE_2D)
    words = " ".join(["Made-up history."] * 120)
    patient = SAMPLE_PATIENT.model_copy(update={"indication": words})
    out = opened(facts, mock_report(facts), patient=patient)
    assert len(pages(out)) > 1 and text_of(out).count("Made-up history.") == 120


def test_the_pdf_does_not_say_that_a_sentence_was_edited() -> None:  # D236; the trail does
    out = opened(sound_card(), mock_report(sound_card()))
    assert out.document is not None
    out.document.findings[0].edited = True
    assert "Edited by" not in text_of(out)


@pytest.mark.parametrize("reviewed", [False, True])
@pytest.mark.parametrize("size", [(400, 120), (120, 400)])
def test_thumbnail_fits_beside_long_name_on_page_one(reviewed: bool, size: tuple[int, int]) -> None:
    out = two_d_reports()["certain"]
    if reviewed:
        out = approved(out)
    assert out.document
    name = "LongName" * 15
    out.document.header[0].value = name
    buf = BytesIO()
    Image.new("L", size, 120).save(buf, format="PNG")
    picture = ReportPicture(buf.getvalue(), "AI tumor outline")
    reader = PdfReader(BytesIO(pdf.render_pdf(out, scan_id=SCAN_ID, picture=picture)))
    first = reader.pages[0]
    assert sum(len(list(page.images)) for page in reader.pages) == 1
    assert len(list(first.images)) == 1
    text = flat(first.extract_text())
    assert name in text.replace(" ", "")
    assert "AI tumor outline" in text and DISCLAIMER in text
    assert (DRAFT_BANNER in text) is not reviewed
    assert all((DRAFT_MARK in page.extract_text()) is not reviewed for page in reader.pages)
    contents = first.get_contents()
    assert contents is not None
    operations = contents.operations
    index = next(i for i, (_, op) in enumerate(operations) if op == b"Do")
    matrix = next(args for args, op in reversed(operations[:index]) if op == b"cm")
    width, height = float(matrix[0]), float(matrix[3])
    assert width <= 35 * mm + 0.001 and height <= 45 * mm + 0.001
    assert width / height == pytest.approx(size[0] / size[1], rel=0.0001)


@pytest.mark.parametrize("reviewed", [False, True])
def test_3d_thumbnail_leaves_room_for_the_disclaimer(reviewed: bool) -> None:
    facts = sound_card()
    out = opened(facts, mock_report(facts), patient=SAMPLE_PATIENT)
    if reviewed:
        out = approved(out)
    buf = BytesIO()
    Image.new("L", (350, 450), 90).save(buf, format="PNG")
    picture = ReportPicture(buf.getvalue(), "AI tumor outline")
    reader = PdfReader(BytesIO(pdf.render_pdf(out, scan_id=SCAN_ID, picture=picture)))
    (page,) = reader.pages
    text = flat(page.extract_text())
    assert text.count(DISCLAIMER) == 2  # report section and footer
    assert text.index("AI tumor outline") < text.index("Examination")
    assert (DRAFT_MARK in text) is not reviewed
