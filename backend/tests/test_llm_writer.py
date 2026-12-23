"""The LLM report writer (app/reports/llm_writer.py, D161-D165) with a scripted fake model.

No test here needs Ollama or the real library: the model is a list of replies, the library a few
synthetic passages. What is checked is the app's own rules around the model.
"""

import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from app.inference.contract import FactsCard, Hemisphere, Region, TumorLabel
from app.models import InputType
from app.rag import search
from app.rag.llm import LlmUnavailableError
from app.rag.prompt import UNCERTAIN_LINE
from app.rag.search import IndexMismatchError
from app.reports.build import build_report
from app.reports.contract import FallbackReason, Report
from app.reports.llm_writer import (
    NO_LOCATION_SENTENCE,
    NO_TUMOR_FINDING,
    NO_TUMOR_IMPRESSION,
    LlmReportWriter,
)
from app.reports.mock import SPECIALIST, MockReportChecker, MockReportWriter
from app.schemas.scans import UNCERTAIN_NOTICE
from tests.test_reports import all_kinds_of_card, card, cards_with_sides, unused_mask

PASSAGE_TEXT = (
    "Gliomas typically show heterogeneous enhancement and surrounding signal change on MRI. "
    "Some low-grade gliomas show no enhancement."
)


def passage(cid: str, topic: str, paper: str) -> dict[str, Any]:
    return {"id": cid, "file": paper, "topic": topic, "title": f"Review {paper}", "year": "2023",
            "page": 7, "text": PASSAGE_TEXT}  # fmt: skip


CHUNKS = [
    passage("chunk_0001", "glioma", "glioma_01.pdf"),
    passage("chunk_0002", "glioma", "glioma_02.pdf"),
    passage("chunk_0003", "meningioma", "meningioma_01.pdf"),
    passage("chunk_0004", "pituitary", "pituitary_01.pdf"),
    passage("chunk_0005", "reporting", "reporting_01.pdf"),
]


class InOrder:
    def rank(self, embedding: list[float], topics: frozenset[str] | None, n: int) -> list[str]:
        return [c["id"] for c in CHUNKS if not topics or c["topic"] in topics][:n]


def library() -> search.Library:
    return search.Library(CHUNKS, InOrder(), lambda text: [1.0])


class FakeModel:
    """Answers with the next scripted reply (a dict is sent as JSON, a str as it is, an exception
    is raised) and records every call."""

    def __init__(self, *replies: object) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, list[dict[str, str]], dict[str, Any]]] = []

    def chat_json(
        self, model: str, messages: Sequence[Mapping[str, str]], options: Mapping[str, Any]
    ) -> str:
        self.calls.append((model, [dict(m) for m in messages], dict(options)))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)


def writer(model: FakeModel, lib: Any = library) -> LlmReportWriter:
    return LlmReportWriter(model, "llama3.1:8b", lib, embed_model="nomic-embed-text")


def reply(findings: list[str], impression: list[str], background: list[str] | None = None) -> dict:  # type: ignore[type-arg]
    background = background or []
    cited = sorted({w.strip("[].") for s in background for w in s.split() if "chunk_" in w})
    return {"findings": findings, "impression": impression, "background": background,
            "sources": cited}  # fmt: skip


GOOD_BACKGROUND = "Typically, gliomas show heterogeneous enhancement [chunk_0001]."


def test_a_good_reply_is_kept_with_its_background_and_sources() -> None:
    facts = card()  # glioma, left, frontal lobe, 24.1 ml
    model = FakeModel(
        reply(
            ["A glioma is present in the left frontal lobe.", "The volume is 24.1 ml."],
            ["Findings are consistent with a glioma."],
            [GOOD_BACKGROUND],
        )
    )
    written = writer(model).write(facts)
    report = written.report
    assert written.fallback is None and not written.test_fault
    assert report.model == "rag-report-1"
    assert report.findings[:2] == [
        "A glioma is present in the left frontal lobe.",
        "The volume is 24.1 ml.",
    ]
    assert not any("outlined in the left" in s for s in report.findings)  # the side was stated
    assert report.impression[-1] == SPECIALIST
    assert [b.text for b in report.background] == [
        "Typically, gliomas show heterogeneous enhancement."
    ]
    assert report.sources == ["chunk_0001"]
    detail = report.source_of(report.background[0])
    assert (detail.title, detail.year, detail.page) == ("Review glioma_01.pdf", 2023, 7)
    assert written.details is not None and written.details.prompt_fingerprint == "5d3b76e0b6f6"
    assert written.details.llm_model == "llama3.1:8b" and written.details.seed == 42


def test_the_prompt_holds_the_card_without_the_mask_file_and_the_passages() -> None:
    facts = card()
    model = FakeModel(reply(["A glioma is present."], ["Glioma."]))
    writer(model).write(facts)
    _, messages, options = model.calls[0]
    text = json.dumps(messages)
    assert "mask" not in text and str(facts.mask_file) not in text
    assert "[chunk_0001]" in text and "[chunk_0003]" not in text  # glioma passages only
    assert options == {"temperature": 0.2, "num_ctx": 4096, "seed": 42}


@pytest.mark.parametrize(
    "wrong",
    [
        "A glioma is present in the right frontal lobe.",
        "It extends into the insula.",
        "The volume is 40 ml.",
        "The tumor measures 3 cm.",
        "There is no extension into the temporal lobe.",
        "The tumor crosses the midline.",
    ],
)
def test_a_claim_the_card_does_not_confirm_is_dropped_and_the_card_fact_added(wrong: str) -> None:
    facts = card()
    model = FakeModel(reply([wrong], ["Glioma."]))
    draft = writer(model).draft(facts)
    assert draft.report is not None
    assert wrong not in draft.report.findings
    assert "A tumor is outlined in the left hemisphere." in draft.report.findings
    assert "It involves the frontal lobe." in draft.report.findings
    assert "The outlined volume is 24.1 ml." in draft.report.findings
    assert any("claim not on the facts card" in d or "imaging detail" in d for d in draft.dropped)


def test_imaging_details_and_the_disclaimer_are_dropped() -> None:
    model = FakeModel(
        reply(
            ["The mass is hyperintense on T2.", "A glioma is present."],
            [
                "Decision support only. Not a diagnosis. "
                "Review by a qualified specialist is required."
            ],
        )
    )
    report = writer(model).write(card()).report
    assert not any("hyperintense" in s for s in report.sentences())
    assert not any("Decision support only" in s for s in report.sentences())


def test_two_sentences_in_one_item_are_split() -> None:
    model = FakeModel(reply(["A glioma is present. It is in the left frontal lobe."], ["Glioma."]))
    report = writer(model).write(card()).report
    assert report.findings[:2] == ["A glioma is present.", "It is in the left frontal lobe."]


def test_invalid_json_is_asked_again_with_the_next_seed() -> None:
    model = FakeModel("not json", reply(["A glioma is present."], ["Glioma."]))
    written = writer(model).write(card())
    assert written.fallback is None
    assert [call[2]["seed"] for call in model.calls] == [42, 43]
    assert written.details is not None and written.details.seed == 43


@pytest.mark.parametrize(
    ("replies", "reason"),
    [
        (("not json", {"findings": "x"}), FallbackReason.INVALID_REPLY),
        ((LlmUnavailableError("down"),), FallbackReason.MODEL_UNAVAILABLE),
    ],
)
def test_failures_fall_back_to_the_fixed_sentences_without_the_deliberate_mistake(
    replies: tuple[object, ...], reason: FallbackReason
) -> None:
    for facts in cards_with_sides():
        written = writer(FakeModel(*replies, *replies)).write(facts)
        assert written.fallback is reason
        assert not written.test_fault
        assert written.report == MockReportWriter(deliberate_faults=False).write(facts).report
        assert written.report.model == MockReportWriter.name


def test_a_report_that_breaks_the_format_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    w = writer(FakeModel(reply(["A glioma is present."], ["Glioma."])))
    monkeypatch.setattr(w, "_final", lambda facts, draft: Report.model_validate({}))
    written = w.write(card())
    assert written.fallback is FallbackReason.INVALID_REPORT and not written.test_fault


def test_overlong_or_broken_sentences_are_dropped_and_the_card_facts_written() -> None:
    model = FakeModel(reply(["x" * 600, "A glioma\u0007 is present."], ["y" * 600]))
    draft = writer(model).draft(card())
    assert draft.report is not None
    assert draft.report.findings[0] == "A tumor is outlined in the left hemisphere."
    assert draft.dropped.count("findings: not a valid sentence") == 2


@pytest.mark.parametrize(
    "error", [FileNotFoundError("no index"), IndexMismatchError("other model")]
)
def test_a_missing_or_mismatched_library_falls_back(error: Exception) -> None:
    def broken() -> search.Library:
        raise error

    written = writer(FakeModel(), broken).write(card())
    assert written.fallback is FallbackReason.LIBRARY_UNAVAILABLE


def test_no_tumor_gets_the_fixed_sentences_and_no_background_or_search() -> None:
    facts = card(label=TumorLabel.NO_TUMOR)

    def never() -> search.Library:
        raise AssertionError("no search for a report without a tumor")

    model = FakeModel(
        reply(
            ["No tumor is seen.", "The left frontal lobe is normal."],
            ["Normal MRI."],
            [GOOD_BACKGROUND],
        )
    )
    written = writer(model, never).write(facts)
    report = written.report
    assert written.fallback is None
    assert report.findings == ["No tumor is seen.", NO_TUMOR_FINDING]
    assert report.impression == ["Normal MRI.", *NO_TUMOR_IMPRESSION]
    assert report.background == [] and report.sources == [] and report.source_details == []
    assert "PASSAGES:\n\n" in model.calls[0][1][1]["content"]  # the prompt got no passages


@pytest.mark.parametrize(
    "facts",
    [card(input_type=InputType.IMAGE_2D), card(hemisphere=Hemisphere.CANNOT_VERIFY)],
    ids=["2d", "no orientation"],
)
def test_without_a_known_location_no_place_is_named(facts: FactsCard) -> None:
    model = FakeModel(
        reply(
            [
                "A glioma is present in the left frontal lobe.",
                "The location cannot be determined from a single image.",
            ],
            ["Glioma."],
        )
    )
    report = writer(model).write(facts).report
    assert NO_LOCATION_SENTENCE in report.findings
    assert not any("left" in s or "cannot be determined" in s for s in report.findings)
    # A side or lobe word without a named region is refused too, also in the stored report.
    again = FakeModel(reply(["A glioma is present in the left lobe."], ["Glioma."]))
    stored = build_report(writer(again), MockReportChecker(), facts, unused_mask())
    assert not any("left" in s for s in stored.report.sentences())


def test_the_uncertain_line_is_the_apps_wording() -> None:
    facts = card(confidence=0.55)
    model = FakeModel(reply(["A glioma is present."], [UNCERTAIN_LINE, "Glioma."]))
    report = writer(model).write(facts).report
    assert report.impression[0] == UNCERTAIN_NOTICE
    assert UNCERTAIN_LINE not in report.impression


@pytest.mark.parametrize(
    "bad",
    [
        "Typically, gliomas arise in the frontal lobe [chunk_0001].",
        "Typically, gliomas are often bilateral [chunk_0001].",
        "Typically, gliomas show enhancement in the cerebral hemispheres [chunk_0001].",
        "Gliomas show heterogeneous enhancement [chunk_0001].",  # does not start "Typically"
        "Typically, gliomas show heterogeneous enhancement [chunk_0009].",  # not a passage
        "Typically, all gliomas glow brightly with sparkles [chunk_0001].",  # not in the passage
    ],
)
def test_a_bad_background_sentence_is_dropped_and_logged_without_its_text(
    bad: str, caplog: pytest.LogCaptureFixture
) -> None:
    model = FakeModel(reply(["A glioma is present."], ["Glioma."], [bad]))
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        report = writer(model).write(card()).report
    assert report.background == [] and report.sources == []
    assert any("dropped: background" in r.getMessage() for r in caplog.records)
    assert all("gliomas" not in r.getMessage() for r in caplog.records)


def test_at_most_two_background_sentences() -> None:
    extra = "In general, gliomas show heterogeneous enhancement on MRI [chunk_0002]."
    model = FakeModel(
        reply(["A glioma is present."], ["Glioma."], [GOOD_BACKGROUND, extra, GOOD_BACKGROUND])
    )
    report = writer(model).write(card()).report
    assert len(report.background) == 2
    assert report.sources == ["chunk_0001", "chunk_0002"]


def test_every_kind_of_result_gives_a_report_that_passes_the_checks() -> None:
    for facts in all_kinds_of_card():
        model = FakeModel(
            reply(["A tumor result is reported."], ["Review the result."], [GOOD_BACKGROUND])
        )
        stored = build_report(writer(model), MockReportChecker(), facts, unused_mask())
        assert stored.fallback is None
        if not facts.tumor_present:
            assert stored.report.background == [] and stored.report.sources == []
        elif facts.tumor_type is not None and facts.tumor_type.label is TumorLabel.GLIOMA:
            assert len(stored.report.background) == 1  # the scripted passage is a glioma one


def test_a_fallback_report_passes_the_checks_and_is_recorded() -> None:
    facts = card()
    stored = build_report(
        writer(FakeModel(LlmUnavailableError("down"))), MockReportChecker(), facts, unused_mask()
    )
    assert stored.fallback is FallbackReason.MODEL_UNAVAILABLE
    assert stored.report.model == MockReportWriter.name
    assert not stored.test_fault


def test_the_mock_writer_says_no_outline_for_a_2d_image() -> None:
    facts = card(input_type=InputType.IMAGE_2D)
    findings = MockReportWriter().write(facts).report.findings
    assert findings[0] == "A tumor is detected; no outline is available for a single 2D image."
    assert "A tumor is outlined in the scan." not in findings
    no_orientation = MockReportWriter().write(card(hemisphere=Hemisphere.CANNOT_VERIFY)).report
    assert no_orientation.findings[0] == "A tumor is outlined in the scan."


def test_regions_listed_are_the_cards() -> None:
    facts = card(regions=(Region.FRONTAL_LOBE, Region.INSULA))
    model = FakeModel(reply(["A glioma is present in the left frontal lobe."], ["Glioma."]))
    report = writer(model).write(facts).report
    assert "It involves the insula." in report.findings
