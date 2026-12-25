"""The report format, the mock writer and the mock checker (no database)."""

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.inference.contract import (
    REGION_WORDS,
    FactsCard,
    Hemisphere,
    Region,
    TumorLabel,
    TumorType,
)
from app.models import InputType, MriSequence
from app.reports import claims, mock
from app.reports.build import InvalidReportError, build_report
from app.reports.contract import (
    BackgroundSentence,
    FallbackReason,
    Report,
    SentenceCheck,
    SentenceStatus,
    SourceDetail,
    StoredReport,
)
from app.reports.interfaces import MaskFile, ReportChecker, ReportWriter, WrittenReport
from app.reports.mock import MockReportChecker, MockReportWriter

MASK = "masks/00000000-0000-4000-8000-000000000001.nii.gz"
VERIFIED = SentenceStatus.VERIFIED
CONTRADICTED = SentenceStatus.CONTRADICTED
CANNOT = SentenceStatus.CANNOT_VERIFY
NO_CLAIM = SentenceStatus.NO_LOCATION_CLAIM


def card(
    *,
    label: TumorLabel = TumorLabel.GLIOMA,
    hemisphere: Hemisphere = Hemisphere.LEFT,
    regions: tuple[Region, ...] = (Region.FRONTAL_LOBE,),
    volume_ml: float = 24.1,
    confidence: float = 0.93,
    input_type: InputType = InputType.VOLUME_3D,
) -> FactsCard:
    """A facts card that follows the contract's rules whatever is asked for."""
    tumor = label is not TumorLabel.NO_TUMOR
    volume = tumor and input_type is InputType.VOLUME_3D
    side = hemisphere if volume else Hemisphere.CANNOT_VERIFY
    return FactsCard(
        input_type=input_type,
        is_brain_mri=True,
        tumor_present=tumor,
        tumor_type=TumorType(label=label, confidence=confidence, uncertain=confidence < 0.7),
        hemisphere=side if tumor else None,
        regions=[] if side is Hemisphere.CANNOT_VERIFY else list(regions),
        volume_ml=volume_ml if volume else None,
        mask_file=MASK if tumor else None,
    )


def suspected_card() -> FactsCard:
    """A 2D tumor that could not be outlined (D186)."""
    return FactsCard(
        input_type=InputType.IMAGE_2D,
        is_brain_mri=True,
        tumor_present=True,
        tumor_type=TumorType(label=TumorLabel.CANNOT_DETERMINE, confidence=None, uncertain=True),
        hemisphere=Hemisphere.CANNOT_VERIFY,
        regions=[],
        volume_ml=None,
        mask_file=None,
    )


def disagree_card() -> FactsCard:
    """The whole image showed no tumor, but an area was outlined (D187, D191)."""
    return FactsCard(
        input_type=InputType.IMAGE_2D,
        is_brain_mri=True,
        tumor_present=True,
        tumor_type=TumorType(label=TumorLabel.PITUITARY, confidence=0.98, uncertain=True),
        hemisphere=Hemisphere.CANNOT_VERIFY,
        regions=[],
        volume_ml=None,
        mask_file=MASK,
    )


def cards_with_sides() -> list[FactsCard]:
    return [
        card(hemisphere=side, confidence=0.55 + step / 100)
        for side in (Hemisphere.LEFT, Hemisphere.RIGHT)
        for step in range(44)
    ]


def fault_card() -> FactsCard:
    return next(c for c in cards_with_sides() if MockReportWriter().write(c).test_fault)


def sound_card() -> FactsCard:
    """With a high confidence, so it is not uncertain either."""
    cards = reversed(cards_with_sides())
    return next(c for c in cards if not MockReportWriter().write(c).test_fault)


def unused_mask() -> MaskFile:
    def read() -> bytes:
        raise AssertionError("the mock checker must not need the mask")

    return MaskFile(path=Path("unused.enc"), read=read)


def check_one(sentence: str, facts: FactsCard) -> SentenceCheck:
    report = Report(findings=[sentence], impression=["Review is required."], sources=[], model="m")
    return MockReportChecker().check(report, facts, unused_mask()).findings[0]


# ---------------------------------------------------------------- the format


def test_the_format_is_the_agreed_four_keys_and_the_two_of_d165() -> None:
    report = MockReportWriter().write(card()).report
    assert list(report.model_dump()) == [
        "findings",
        "impression",
        "sources",
        "model",
        "background",
        "source_details",
    ]
    assert report.sources == [] and report.background == [] and report.source_details == []
    assert report.model == "mock-report-1"


def test_a_report_from_the_rag_package_is_accepted() -> None:
    text = (
        '{"findings": ["A mass of approx. 24.1 ml lies in the left frontal lobe."],'
        ' "impression": ["Findings suggest a glioma."],'
        ' "sources": ["who-2021:gliomas#12"], "model": "llama3.1-8b-rag"}'
    )
    assert Report.model_validate_json(text).sources == ["who-2021:gliomas#12"]


@pytest.mark.parametrize(
    "change",
    [
        {"findings": ["The tumor is on the left. It is on the right."]},
        {"findings": ["First line\nsecond line"]},
        {"findings": ["Hidden‮text"]},
        {"findings": [""]},
        {"findings": [" padded "]},
        {"findings": ["x" * 501]},
        {"findings": []},
        {"impression": []},
        {"findings": [{"text": "x", "status": "verified"}]},
        {"sources": ["a chunk id with spaces"]},
        {"model": ""},
        {"status": "verified"},
    ],
)
def test_a_broken_report_is_refused(change: dict[str, object]) -> None:
    good = {"findings": ["One."], "impression": ["Two."], "sources": [], "model": "m"}
    Report.model_validate(good)
    with pytest.raises(ValidationError):
        Report.model_validate({**good, **change})


# ---------------------------------------------------------------- regions: one list


def test_every_region_has_words_and_its_own_name_is_found() -> None:
    assert set(REGION_WORDS) == set(Region)
    for region in Region:
        found = claims.extract(f"It involves the {region.value}.")
        assert [(c.side, c.region) for c in found] == [(None, region)]


def test_the_writer_and_the_checker_agree_on_every_region() -> None:
    for region in Region:
        facts = card(regions=(region,))
        sentence = f"It involves the {region.value}."
        assert sentence in MockReportWriter().write(facts).report.findings
        assert check_one(sentence, facts).status is VERIFIED


# ---------------------------------------------------------------- the mock checker


@pytest.mark.parametrize(
    ("sentence", "status"),
    [
        ("A tumor is outlined in the left hemisphere.", VERIFIED),
        ("A tumor is outlined in the right hemisphere.", CONTRADICTED),
        ("The lesion is bilateral.", CONTRADICTED),
        ("It lies in the midline.", CONTRADICTED),
        ("It involves the frontal lobe.", VERIFIED),
        ("It involves the cerebellum.", CONTRADICTED),
        ("It involves the frontal and parietal lobes.", CONTRADICTED),
        ("The left frontal mass measures 24.1 ml.", VERIFIED),
        ("The left frontal mass measures 30 ml.", CONTRADICTED),
        ("The volume is 24.5 ml.", VERIFIED),
        # The status is about the place only (D115); the evidence says the type was not checked.
        ("There is a glioma in the left frontal lobe.", VERIFIED),
        ("There is a glioma in the right frontal lobe.", CONTRADICTED),
        ("The appearance suggests a glioma.", NO_CLAIM),
        ("There is no extension into the right hemisphere.", CANNOT),
        ("Review by a qualified specialist is required.", NO_CLAIM),
        ("The result is uncertain.", NO_CLAIM),
        # A midline shift is not a claim, so it no longer hides the volume (D131).
        ("There is no midline shift, and the volume is 24.1 ml.", VERIFIED),
        ("There is no midline shift; the mass is in the left frontal lobe.", VERIFIED),
        ("The frontal horn of the right lateral ventricle is compressed.", NO_CLAIM),
        # Negated claims: contradicted only when the outline shows exactly what is denied (D133).
        ("The frontal lobe is not involved.", CONTRADICTED),
        ("There is no extension into the left frontal lobe.", CONTRADICTED),
        ("There is no extension into the right frontal lobe.", CANNOT),
        ("The cerebellum is not involved.", CANNOT),
        ("The mass is in the left frontal lobe, without extension into the insula.", CANNOT),
        # Hedged claims are checked like definite ones (D133).
        ("The mass likely arises from the left frontal lobe.", VERIFIED),
        ("Possible involvement of the right frontal lobe.", CONTRADICTED),
        # Not on the facts card (D133).
        ("The mass measures 3.2 x 2.8 x 2.5 cm.", CANNOT),
        ("The tumor crosses the midline.", CANNOT),
    ],
)
def test_statuses_against_a_left_frontal_tumor(sentence: str, status: SentenceStatus) -> None:
    assert check_one(sentence, card()).status is status


def test_the_worst_claim_decides() -> None:
    """Contradicted, then cannot verify, then verified."""
    no_region = card(regions=())
    assert check_one("It is in the left frontal lobe.", no_region).status is CANNOT
    assert check_one("It is in the right frontal lobe.", no_region).status is CONTRADICTED
    assert check_one("It is in the left frontal lobe and measures 90 ml.", card()).status is (
        CONTRADICTED
    )


def test_a_verified_place_does_not_confirm_the_type() -> None:
    check = check_one("There is a glioma in the left frontal lobe.", card())
    assert check.evidence.endswith(mock.TYPE_UNCHECKED)


def test_every_claim_is_stored_with_its_own_status() -> None:
    sentence = "The mass is in the left frontal lobe, possibly extending into the cerebellum."
    check = check_one(sentence, card())
    assert check.status is CONTRADICTED
    got = [(c.region, c.certainty.value, c.status) for c in check.claims]
    assert got == [
        (Region.FRONTAL_LOBE, "definite", VERIFIED),
        (Region.CEREBELLUM, "hedged", CONTRADICTED),
    ]
    assert [sentence[c.start : c.end] for c in check.claims] == ["left frontal lobe", "cerebellum"]


def test_a_sentence_without_claims_stores_none() -> None:
    assert check_one("The result is uncertain.", card()).claims == []


def test_evidence_says_what_the_outline_shows() -> None:
    check = check_one("A tumor is outlined in the right hemisphere.", card())
    assert check.evidence == "The tumor outline is in: left hemisphere."


@pytest.mark.parametrize(
    "facts",
    [
        card(label=TumorLabel.NO_TUMOR),
        card(input_type=InputType.IMAGE_2D),
        card(hemisphere=Hemisphere.CANNOT_VERIFY),
    ],
    ids=["no tumor", "2d", "no orientation"],
)
def test_a_location_that_cannot_be_checked_is_never_verified(facts: FactsCard) -> None:
    assert check_one("The tumor is in the left frontal lobe.", facts).status is CANNOT
    assert check_one("Review by a qualified specialist is required.", facts).status is NO_CLAIM


# ---------------------------------------------------------------- the mock writer


def test_a_sound_report_is_never_contradicted() -> None:
    stored = build_report(MockReportWriter(), MockReportChecker(), sound_card(), unused_mask())
    statuses = {c.status for c in (*stored.checks.findings, *stored.checks.impression)}
    assert statuses == {VERIFIED, NO_CLAIM}
    assert stored.test_fault is False


def test_a_deliberate_mistake_is_marked_and_found_by_the_checker() -> None:
    stored = build_report(MockReportWriter(), MockReportChecker(), fault_card(), unused_mask())
    assert stored.test_fault is True
    assert stored.checks.findings[0].status is CONTRADICTED
    assert CONTRADICTED not in [c.status for c in stored.checks.findings[1:]]
    assert CONTRADICTED not in [c.status for c in stored.checks.impression]


def test_about_one_in_four_reports_with_a_side_has_the_mistake() -> None:
    cards = cards_with_sides()
    faults = sum(MockReportWriter().write(c).test_fault for c in cards)
    assert 0.12 < faults / len(cards) < 0.38


def all_kinds_of_card() -> list[FactsCard]:
    return [suspected_card()] + [
        card(
            label=label,
            hemisphere=side,
            input_type=kind,
            confidence=confidence,
            volume_ml=volume,
            regions=regions,
        )
        for label in TumorLabel
        if label is not TumorLabel.CANNOT_DETERMINE
        for side in Hemisphere
        for kind in InputType
        for confidence in (0.55, 0.699, 0.98)
        for volume in (0.0, 0.04, 24.1)
        for regions in ((), (Region.INSULA,), (Region.INSULA, Region.THALAMUS))
    ]


def test_every_kind_of_result_gives_a_valid_report() -> None:
    sequences = claims._words(*(s.value for s in MriSequence), "contrast")
    for facts in all_kinds_of_card():
        assert facts.tumor_type is not None
        mask = unused_mask() if facts.mask_file else None
        stored = build_report(MockReportWriter(), MockReportChecker(), facts, mask)
        report = stored.report
        text = " ".join(report.sentences())
        assert mock.SPECIALIST in report.impression
        assert (mock.UNCERTAIN in report.impression) is facts.tumor_type.uncertain
        # The stored label "t1c" is an assumption, so no report may name a sequence (D94).
        assert not sequences.search(text)
        if facts.hemisphere in (None, Hemisphere.CANNOT_VERIFY):
            assert not claims.names_location(text)
        # A contradiction in a mock report is always the deliberate one, and always marked.
        checks = (*stored.checks.findings, *stored.checks.impression)
        assert any(c.status is CONTRADICTED for c in checks) is stored.test_fault


def test_the_same_result_always_gives_the_same_report() -> None:
    other_mask = "masks/00000000-0000-4000-8000-000000000002.nii.gz"
    first = fault_card()
    again = first.model_copy(update={"mask_file": other_mask})
    assert MockReportWriter().write(first) == MockReportWriter().write(again)


def test_confidence_is_rounded_down() -> None:
    report = MockReportWriter().write(card(confidence=0.699)).report
    assert any("model confidence 69%" in s for s in report.findings)


# ---------------------------------------------------------------- rules for any writer


class FakeWriter(ReportWriter):
    name = "fake"

    def __init__(self, sentence: str, *, model: str = "fake", fault: bool = False) -> None:
        report = Report(findings=[sentence], impression=["Two."], sources=[], model=model)
        self._out = WrittenReport(report, fault)

    def write(self, facts: FactsCard) -> WrittenReport:
        return self._out


class ShortChecker(ReportChecker):
    name = "short"

    def check_sentences(
        self, sentences: Sequence[str], facts: FactsCard, mask: MaskFile | None
    ) -> list[SentenceCheck]:
        return []


@pytest.mark.parametrize("sentence", ["It is on the left.", "It is in the occipital lobe."])
@pytest.mark.parametrize(
    "facts",
    [card(input_type=InputType.IMAGE_2D), card(hemisphere=Hemisphere.CANNOT_VERIFY)],
    ids=["2d", "no orientation"],
)
def test_naming_a_place_that_cannot_be_verified_is_refused(facts: FactsCard, sentence: str) -> None:
    with pytest.raises(InvalidReportError):
        build_report(FakeWriter(sentence), MockReportChecker(), facts, unused_mask())


def test_a_real_writer_cannot_mark_a_mistake_as_a_test() -> None:
    with pytest.raises(InvalidReportError):
        build_report(FakeWriter("One.", fault=True), MockReportChecker(), card(), unused_mask())


def test_a_report_naming_another_model_is_refused() -> None:
    with pytest.raises(InvalidReportError):
        build_report(FakeWriter("One.", model="x"), MockReportChecker(), card(), unused_mask())


def test_a_sentence_without_a_check_is_refused() -> None:
    with pytest.raises(InvalidReportError):
        build_report(FakeWriter("One."), ShortChecker(), card(), unused_mask())


# ---------------------------------------------------------------- background (D165)
DETAIL = SourceDetail(id="chunk_0001", title="A review of glioma imaging", year=2023, page=4)


class BackgroundWriter(ReportWriter):
    name = "background"

    def __init__(self, *texts: str) -> None:
        self.texts = texts

    def write(self, facts: FactsCard) -> WrittenReport:
        report = Report(
            findings=["A tumor is present."],
            impression=["Review by a qualified specialist is required."],
            sources=["chunk_0001"],
            model=self.name,
            background=[BackgroundSentence(text=t, source="chunk_0001") for t in self.texts],
            source_details=[DETAIL],
        )
        return WrittenReport(report)


def test_a_general_background_is_kept_and_gets_no_status() -> None:
    text = "Typically, gliomas show heterogeneous enhancement."
    stored = build_report(BackgroundWriter(text), MockReportChecker(), card(), unused_mask())
    assert [b.text for b in stored.report.background] == [text]
    assert stored.report.source_of(stored.report.background[0]) == DETAIL
    assert len(stored.checks.findings) == 1 and len(stored.checks.impression) == 1


@pytest.mark.parametrize(
    "text",
    [
        "Typically, gliomas arise in the frontal lobe.",
        "Typically, gliomas arise in the cerebral hemispheres.",
        "In general, lesions are often bilateral.",
        "Typically, a lobe may be affected.",
        "In general, pituitary adenomas arise in the sella.",
        "Typically, tumors of the left side enhance.",
        "In general, meningiomas may reach the midline.",
        "Typically, the thalamic lesions enhance.",
    ],
)
def test_a_background_sentence_naming_a_place_is_refused(text: str) -> None:
    assert claims.names_place_word(text)
    with pytest.raises(InvalidReportError, match="names a place"):
        build_report(BackgroundWriter(text), MockReportChecker(), card(), unused_mask())


def test_a_report_without_a_tumor_has_no_background() -> None:
    writer = BackgroundWriter("Typically, gliomas show heterogeneous enhancement.")
    with pytest.raises(InvalidReportError, match="no background"):
        build_report(writer, MockReportChecker(), card(label=TumorLabel.NO_TUMOR), None)


def test_a_report_stored_before_d165_still_opens() -> None:
    old = (
        '{"report": {"findings": ["A tumor is present."], "impression": ["Two."], '
        '"sources": [], "model": "mock-report-1"}, '
        '"checks": {"findings": [{"status": "no_location_claim", "evidence": "None."}], '
        '"impression": [{"status": "no_location_claim", "evidence": "None."}]}, '
        '"checker": "mock-check-1", "test_fault": false}'
    )
    stored = StoredReport.model_validate_json(old)
    assert stored.report.background == [] and stored.report.source_details == []
    assert stored.fallback is None and stored.writer_details is None


def test_a_fallback_report_is_never_also_a_deliberate_test_mistake() -> None:
    stored = build_report(MockReportWriter(), MockReportChecker(), sound_card(), unused_mask())
    data = stored.model_dump(mode="json")

    def read(**change: object) -> StoredReport:
        return StoredReport.model_validate_json(json.dumps(data | change))

    assert read(fallback="model_unavailable").fallback is FallbackReason.MODEL_UNAVAILABLE
    with pytest.raises(ValidationError):
        read(fallback="model_unavailable", test_fault=True)
    with pytest.raises(ValidationError):
        read(fallback="some_other_reason")


def test_when_the_checks_disagree_no_writer_is_asked() -> None:
    """So no language model can state a type or a confidence for such a result (D191)."""

    class NeverAsked(MockReportWriter):
        def write(self, facts: FactsCard) -> WrittenReport:
            raise AssertionError("the writer was asked")

    stored = build_report(
        NeverAsked(), MockReportChecker(), disagree_card(), unused_mask(), checks_disagree=True
    )
    assert stored.report.impression == [
        "Checks disagree: possible abnormal area.",
        "Specialist review required.",
    ]
    assert "Outline resembles: pituitary." in stored.report.findings
    text = " ".join(stored.report.sentences())
    assert "%" not in text and "pituitary tumor" not in text and "suggests" not in text
    assert not stored.test_fault and stored.fallback is None
    assert {c.status for c in (*stored.checks.findings, *stored.checks.impression)} == {
        SentenceStatus.NO_LOCATION_CLAIM
    }
