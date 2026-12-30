"""The Report trail (D211): six steps in plain words, from what is stored, without the name of any
model or tool. Made-up results, the real location and size check, a scripted report writer."""

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.cgvm.checker import CgvmReportChecker
from app.core.time import utcnow
from app.inference.contract import FactsCard, Hemisphere, TumorLabel
from app.models import Analysis, InputType, ReportRecord, ReportStatus, Scan, T2State
from app.rag.llm import LlmUnavailableError
from app.reports import trail
from app.reports.build import build_report
from app.reports.contract import FallbackReason, SentenceStatus, StoredReport
from app.reports.excerpts import MODEL_NAMES
from app.reports.interfaces import MaskFile, ReportWriter
from app.reports.layout import NOTE_2D, NOTE_2D_NO_TYPE
from app.reports.mock import MockReportChecker, MockReportWriter
from app.reports.trail import NOT_RECORDED, removed_because, trail_out
from app.schemas.scans import VIEW_REASONS, uncertain_reason
from app.schemas.trail import TrailOut
from app.services.reports import OpenedReport
from tests.make_report_samples import SCAN_ID
from tests.test_llm_writer import GOOD_BACKGROUND, FakeModel, reply, writer
from tests.test_reports import card, disagree_card, suspected_card
from tests.test_reports_api import outline

BANNED = re.compile(
    r"resnet|convnext|u-net|unet|nnu-net|densenet|llama|ollama|chroma|cgvm|nomic|"
    r"mock-|rag-report|torch|monai",
    re.IGNORECASE,
)
CHECKER = CgvmReportChecker()
LEFT = MaskFile(path=Path("unused.enc"), read=lambda: outline(Hemisphere.LEFT))

DETAILS_3D: dict[str, Any] = {
    "files": [{"model": "gate2", "version": "1", "file": "densenet_x.onnx", "sha256": "0" * 64}],
    "volumes": {"tumor_core_ml": 24.4, "whole_tumor_ml": 41.0},
    "classifier": {
        "probabilities": {"glioma": 0.62, "meningioma": 0.30, "pituitary": 0.06, "no_tumor": 0.02},
        "temperature": 1.4,
        "calibrated": True,
    },
}


def trail_of(
    facts: FactsCard, content: StoredReport, details: dict[str, Any] | None = None
) -> TrailOut:
    now = utcnow()
    scan = Scan(
        id=SCAN_ID,
        input_type=facts.input_type or InputType.VOLUME_3D,
        orientation_missing=False,
        study_3d=True,
        study_t2=T2State.PRESENT,
    )
    analysis = Analysis(
        scan_id=SCAN_ID, facts=facts.model_dump(mode="json"), model_name="real-3d-1",
        created_at=now, model_details=details,
    )  # fmt: skip
    record = ReportRecord(status=ReportStatus.DONE, created_at=now, finished_at=now)
    out = trail_out(OpenedReport(scan, analysis, record, content), UTC)
    assert not BANNED.search(out.model_dump_json()), "a model or tool is named"
    return out


def written(facts: FactsCard, by: ReportWriter, mask: MaskFile | None = LEFT) -> StoredReport:
    return build_report(by, CHECKER, facts, mask)


def llm_report(facts: FactsCard) -> StoredReport:
    return written(
        facts,
        writer(
            FakeModel(
                reply(
                    [
                        "A glioma is present in the left frontal lobe.",
                        "The tumor crosses the midline.",
                        "The volume is 24.4 ml.",
                    ],
                    ["Findings are consistent with a glioma."],
                    [GOOD_BACKGROUND, "An nnU-Net always finds gliomas."],
                )
            )
        ),
    )


def test_the_whole_trail_of_a_written_report() -> None:
    facts = card(volume_ml=24.4)
    out = trail_of(facts, llm_report(facts), DETAILS_3D)

    assert out.facts.note == trail.GIVEN_WITH_PASSAGES
    given = {f.label: f.value for f in out.facts.given}
    assert given == {
        "Scan": "3D scan",
        "Tumor type": "Glioma (93% confidence)",
        "Certainty": "Certain",
        "Side": "Left hemisphere",
        "Regions": "Frontal lobe",
        "Tumor core volume": "24.4 mL",
    }
    assert [f.label for f in out.facts.also_measured] == ["Whole tumor volume, with edema"]

    used = [p for p in out.passages.passages if p.used_for]
    assert [p.used_for for p in used] == [["Typically, gliomas show heterogeneous enhancement."]]
    assert len(out.passages.passages) > 1  # the ones that were not used are listed too
    assert all(p.excerpt is None or len(p.excerpt) <= 200 for p in out.passages.passages)

    texts = [s.text for s in out.draft.sentences]
    assert "The tumor crosses the midline." in texts and GOOD_BACKGROUND in texts

    removed = {r.text: r.reason for r in out.safety_filter.removed}
    assert removed["The tumor crosses the midline."] == (
        "It says something that is not in the measured facts."
    )
    assert (
        f"An {trail.NAME_LEFT_OUT} always finds gliomas." in removed
        and out.safety_filter.note is None
    )

    first = out.check.sentences[0]
    assert first.status is SentenceStatus.VERIFIED
    (claim,) = first.claims
    assert (claim.quote, claim.said) == ("left frontal lobe", "left frontal lobe")
    assert claim.measured[0].endswith("of the tumor is in the left frontal lobe.")
    assert claim.atlas_labels == [11]
    volume = next(s for s in out.check.sentences if "volume" in s.text)
    assert volume.claims[0].measured[0].startswith("Tumor outline: 24.4 mL.")
    assert volume.claims[0].atlas_labels == []

    assert out.final.status == "AI draft, not yet reviewed" and out.final.history == []
    assert out.final.sentences[0].text == first.text


def test_a_contradicted_sentence_shows_what_was_said_and_what_was_measured() -> None:
    facts = card()
    by = MockReportWriter()
    report = by.write(facts).report
    wrong = report.model_copy(update={"findings": ["The tumor is in the right frontal lobe."]})
    content = StoredReport(
        report=wrong,
        checks=CHECKER.check(wrong, facts, LEFT),
        checker=CHECKER.name,
        test_fault=False,
        passages=[],
    )
    sentence = trail_of(facts, content).check.sentences[0]
    assert sentence.status is SentenceStatus.CONTRADICTED
    assert sentence.claims[0].said == "right frontal lobe"
    assert sentence.claims[0].measured == ["None of the tumor is in the right frontal lobe."]
    assert sentence.claims[0].atlas_labels == [12]


def test_an_uncertain_result_names_the_second_type_beside_the_facts() -> None:
    facts = card(confidence=0.62)
    out = trail_of(facts, written(facts, MockReportWriter(deliberate_faults=False)), DETAILS_3D)
    also = {f.label: f.value for f in out.facts.also_measured}
    assert also["Second most likely"] == "Meningioma (30%)"
    assert {f.label: f.value for f in out.facts.given}["Certainty"] == "Uncertain"


def one_line(out: TrailOut) -> str:
    """Steps 2 to 4 say the same line, which the page shows once (D236)."""
    assert out.passages.note == out.draft.note == out.safety_filter.note
    assert out.draft.note is not None and out.draft.note.startswith("Written from fixed sentences")
    assert out.facts.note == trail.GIVEN_FIXED
    return out.draft.note


def test_fixed_sentences_by_design_say_that_there_was_no_draft() -> None:
    facts = card()
    out = trail_of(facts, written(facts, MockReportWriter(deliberate_faults=False)))
    assert one_line(out) == trail.FIXED_BY_DESIGN
    for special in (suspected_card(), disagree_card()):  # the real writer is never asked (D186)
        by = writer(FakeModel())
        content = build_report(
            by, CHECKER, special, None, checks_disagree=special == disagree_card()
        )
        assert one_line(trail_of(special, content)) == trail.FIXED_BY_DESIGN


def test_only_a_writer_that_was_not_there_is_called_not_available() -> None:
    facts = card()
    down = written(facts, writer(FakeModel(LlmUnavailableError("down"))))
    assert one_line(trail_of(facts, down)) == (
        "Written from fixed sentences because the local AI writer was not available."
    )
    library = down.model_copy(update={"fallback": FallbackReason.LIBRARY_UNAVAILABLE})
    assert one_line(trail_of(facts, library)) == trail.FIXED_NO_LIBRARY
    lines = {
        trail.FIXED_NO_LIBRARY,
        trail.FIXED_REFUSED,
        trail.FIXED_UNREADABLE,
        trail.FIXED_BY_DESIGN,
    }
    assert not any("AI writer was not available" in line for line in lines)


def test_a_refused_draft_says_so_and_can_still_be_read() -> None:
    facts = card()
    content = llm_report(facts).model_copy(update={"fallback": FallbackReason.INVALID_REPORT})
    out = trail_of(facts, content)
    assert one_line(out) == (
        "Written from fixed sentences: the AI draft did not pass the safety checks."
    )
    assert out.draft.sentences and out.safety_filter.removed and out.passages.passages


def test_a_report_without_a_tumor() -> None:
    facts = card(label=TumorLabel.NO_TUMOR)
    model = FakeModel(reply(["No tumor is seen."], ["No tumor is identified."]))
    out = trail_of(facts, written(facts, writer(model), None))
    assert out.facts.note == trail.GIVEN_ONLY
    assert (out.passages.note, out.passages.passages) == (trail.NO_PASSAGES_NEEDED, [])
    assert (out.check.note, out.check.sentences) == (trail.CHECK_NO_TUMOR, [])


def test_nothing_removed_says_that_every_sentence_passed() -> None:
    facts = card()
    model = FakeModel(
        reply(["A glioma is present in the left frontal lobe."], ["A glioma is likely."])
    )
    out = trail_of(facts, written(facts, writer(model)))
    assert (out.safety_filter.note, out.safety_filter.removed) == (trail.ALL_PASSED, [])


@pytest.mark.parametrize(
    ("facts", "note"),
    [
        (card(input_type=InputType.IMAGE_2D), trail.CHECK_2D),
        (disagree_card(), trail.CHECK_2D),
        (suspected_card(), trail.CHECK_2D_NO_OUTLINE),
    ],
)
def test_a_2d_image_says_what_it_shows(facts: FactsCard, note: str) -> None:
    out = trail_of(facts, written(facts, MockReportWriter(deliberate_faults=False)))
    assert (out.check.note, out.check.sentences) == (note, [])


@pytest.mark.parametrize(
    ("facts", "limit"),
    [
        (card(input_type=InputType.IMAGE_2D), NOTE_2D),
        (suspected_card(), NOTE_2D_NO_TYPE),
        (card(input_type=InputType.IMAGE_2D, label=TumorLabel.NO_TUMOR), None),
        (card(label=TumorLabel.NO_TUMOR), None),
        (card(), None),
    ],
)
def test_a_2d_image_has_one_line_instead_of_side_region_and_volume(
    facts: FactsCard, limit: str | None
) -> None:  # D245
    out = trail_of(facts, written(facts, MockReportWriter(deliberate_faults=False))).facts
    assert out.limit == limit
    labels = {f.label for f in [*out.given, *out.also_measured]}
    located = facts.tumor_present and facts.input_type is InputType.VOLUME_3D
    assert labels.isdisjoint({"Side", "Regions", "Side and regions", "Tumor volume"}) != located


def test_when_the_checks_disagree_no_type_is_stated() -> None:
    facts = disagree_card()
    content = build_report(MockReportWriter(), CHECKER, facts, None, checks_disagree=True)
    out = trail_of(facts, content, {"files": [], "presence": {"result": "checks_disagree"}})
    given = " ".join(f.value for f in out.facts.given)
    assert "Checks disagree" in given and "%" not in given and "ituitary" not in given


def test_an_unreadable_draft_is_shown_as_it_was() -> None:
    facts = card()
    out = trail_of(facts, written(facts, writer(FakeModel("not json", "still not json"))))
    assert (one_line(out), out.draft.reply) == (trail.FIXED_UNREADABLE, "still not json")
    assert all(not p.used_for for p in out.passages.passages)


def test_older_reports_say_not_recorded_for_the_missing_step_only() -> None:
    facts = card()
    content = llm_report(facts).model_copy(update={"passages": None, "raw_draft": None})
    out = trail_of(facts, content)
    assert out.passages.note == out.draft.note == out.safety_filter.note == NOT_RECORDED
    # The passage a background sentence came from was always stored.
    assert [p.used_for for p in out.passages.passages] == [
        ["Typically, gliomas show heterogeneous enhancement."]
    ]
    assert out.check.note is None and out.check.sentences

    report = content.report
    mock = MockReportChecker()
    earlier = content.model_copy(
        update={"checks": mock.check(report, facts, LEFT), "checker": mock.name}
    )
    out = trail_of(facts, earlier)
    assert (out.check.note, out.check.sentences) == (NOT_RECORDED, [])
    assert out.final.sentences

    failed = content.model_copy(update={"fallback": FallbackReason.INVALID_REPLY})
    # Its draft was not stored, but why it has fixed sentences was (D236).
    assert one_line(trail_of(facts, failed)) == trail.FIXED_UNREADABLE


def test_every_reason_of_the_filter_has_plain_words() -> None:
    source = (Path(trail.__file__).parent / "llm_writer.py").read_text(encoding="utf-8")
    reasons = re.findall(r'drop\((?:[^()"]*, )?"(\w[^"]+)"', source)
    checks = Path(trail.__file__).parents[1] / "rag" / "checks.py"
    reasons += re.findall(r'probs\.append\("([^"]+)"\)', checks.read_text(encoding="utf-8"))
    assert len(reasons) > 20
    assert [r for r in reasons if removed_because(r) == trail.OTHER_REASON] == []
    assert removed_because("no tumor, bad_id").count(".") == 2
    assert removed_because("something new") == trail.OTHER_REASON


def test_no_text_of_the_trail_names_a_model() -> None:
    fixed = [v for k, v in vars(trail).items() if k.isupper() and isinstance(v, str)]
    assert len(fixed) > 10
    assert [t for t in [*trail.REMOVED_BECAUSE.values(), *fixed] if MODEL_NAMES.search(t)] == []


def test_an_edit_is_shown_with_who_when_and_both_sentences() -> None:
    from app.reports.review import Edit, EditText, Review
    from app.reports.trail import _final_step

    facts = card()
    content = written(facts, MockReportWriter(deliberate_faults=False))
    old, new = content.report.findings[0], "The tumor lies in the left frontal lobe."
    check = CHECKER.check_sentences([new], facts, LEFT)[0]
    edit = Edit(
        number=1,
        at=datetime(2026, 12, 25, 9, 30, tzinfo=UTC),
        section="findings",
        index=0,
        text=EditText(old=old, new=new, check=check),
        status_before=SentenceStatus.VERIFIED,
        status_after=SentenceStatus.VERIFIED,
    )
    review = Review(version="1.0", edits=(edit,), editor="clinician@example.com")
    final = _final_step(content, review, UTC)
    assert (final.sentences[0].text, final.sentences[0].original) == (new, old)
    (entry,) = final.history
    assert (entry.at, entry.by) == ("25 December 2026, 09:30 (UTC)", "clinician@example.com")
    assert (entry.old, entry.new, entry.status_after) == (old, new, "Verified")


def details_2d(**canonical: object) -> dict[str, Any]:
    return {
        "files": [],
        "presence": {"result": "both_tumor"},
        "canonical": {"view": "axial", "changed": False, **canonical},
    }


@pytest.mark.parametrize(
    ("canonical", "note"),
    [
        ({}, trail.IMAGE_AS_UPLOADED),
        (
            {"changed": True, "frame_removed": True, "turned_degrees": -20.5, "moved": True},
            "Before the checks, the image was cut out of its frame, turned upright by 20 degrees "
            "and centered on a black square. The outline is shown on the original image.",
        ),
        (
            {"changed": True, "brightness_scaled": True},
            "Before the checks, the image was adjusted in brightness. "
            "The outline is shown on the original image.",
        ),
    ],
)
def test_the_trail_says_how_a_2d_image_was_changed(canonical: dict[str, Any], note: str) -> None:
    facts = card(input_type=InputType.IMAGE_2D)
    out = trail_of(facts, llm_report(facts), details_2d(**canonical))
    assert out.facts.image_note == note


def test_an_image_analysed_as_uploaded_has_no_such_note() -> None:
    facts = card(input_type=InputType.IMAGE_2D)
    assert trail_of(facts, llm_report(facts)).facts.image_note is None


@pytest.mark.parametrize("view", ["side", "front", "unknown", "axial"])
def test_an_image_that_does_not_look_axial_says_why_it_is_uncertain(view: str) -> None:
    analysis = Analysis(model_details=details_2d(view=view))
    assert uncertain_reason(analysis) == VIEW_REASONS.get(view)
    disagree = {**details_2d(view=view), "presence": {"result": "checks_disagree"}}
    assert "two checks" in (uncertain_reason(Analysis(model_details=disagree)) or "")
