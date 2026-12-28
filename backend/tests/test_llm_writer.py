"""The LLM report writer (app/reports/llm_writer.py, D161-D165) with a scripted fake model.

No test here needs Ollama or the real library: the model is a list of replies, the library a few
synthetic passages. What is checked is the app's own rules around the model.
"""

import json
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from app.inference.contract import FactsCard, Hemisphere, Region, TumorLabel
from app.models import InputType
from app.rag import checks as rag_checks
from app.rag import search
from app.rag.llm import LlmUnavailableError, LoadedModel, ModelFailedError
from app.rag.prompt import MAX_PROMPT_TOKENS, UNCERTAIN_LINE
from app.rag.search import IndexMismatchError
from app.rag.tokens import UnsupportedTokenizerError
from app.reports import claims, llm_writer
from app.reports.build import build_report
from app.reports.contract import FallbackReason, Report, StoredReport
from app.reports.llm_writer import (
    NO_LOCATION_SENTENCE,
    NO_TUMOR_FINDING,
    NO_TUMOR_IMPRESSION,
    LlmReportWriter,
)
from app.reports.mock import SPECIALIST, MockReportChecker, MockReportWriter
from app.schemas.scans import UNCERTAIN_NOTICE
from tests.test_reports import (
    MASK,
    all_kinds_of_card,
    card,
    cards_with_sides,
    suspected_card,
    unused_mask,
)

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

    def __init__(self, *replies: object, tokens: list[int] | None = None) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, list[dict[str, str]], dict[str, Any]]] = []
        self.tokens = list(tokens or [])  # prompt token counts to report, in order (D169)
        self.counted = 0

    def prompt_tokens(self, model: str, messages: Sequence[Mapping[str, str]]) -> int:
        self.counted += 1
        return self.tokens.pop(0) if self.tokens else 1000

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
    # the model's volume sentence gives way to the app's tumor core volume (D178)
    assert report.findings[:2] == [
        "A glioma is present in the left frontal lobe.",
        "The tumor core volume is 24.1 ml.",
    ]
    assert not any("outlined in the left" in s for s in report.findings)  # the side was stated
    assert report.impression[-1] == SPECIALIST
    assert [b.text for b in report.background] == [
        "Typically, gliomas show heterogeneous enhancement."
    ]
    assert report.sources == ["chunk_0001"]
    detail = report.source_of(report.background[0])
    assert (detail.title, detail.year, detail.page) == ("Review glioma_01.pdf", 2023, 7)
    assert written.details is not None and written.details.prompt_fingerprint == "52d919ef151c"
    assert written.details.llm_model == "llama3.1:8b" and written.details.seed == 42


def test_the_prompt_holds_the_card_without_the_mask_file_and_the_passages() -> None:
    facts = card()
    model = FakeModel(reply(["A glioma is present."], ["Glioma."]))
    writer(model).write(facts)
    _, messages, options = model.calls[0]
    text = json.dumps(messages)
    assert "mask" not in text and str(facts.mask_file) not in text
    assert "[chunk_0001]" in text and "[chunk_0003]" not in text  # glioma passages only
    assert options == {"temperature": 0.2, "num_ctx": 4096, "num_predict": 400, "seed": 42}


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
    assert "The tumor core volume is 24.1 ml." in draft.report.findings
    assert any(
        "claim not on the facts card" in d or "imaging detail" in d or "volume (the app's" in d
        for d in draft.dropped
    )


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
    # "No tumor is seen." repeats the app's fixed line, which is kept (D170)
    assert report.findings == [NO_TUMOR_FINDING]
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


@pytest.mark.parametrize(
    "wrong", ["This is a single 2D image.", "The study is a single image.", "One 2D slice."]
)
def test_a_3d_scan_is_never_called_a_2d_image(wrong: str) -> None:
    """The frozen prompt says so for every card without a location (D184)."""
    facts = card(hemisphere=Hemisphere.CANNOT_VERIFY)
    report = writer(FakeModel(reply([wrong], ["Glioma.", wrong]))).write(facts).report
    assert wrong not in report.sentences()
    assert NO_LOCATION_SENTENCE in report.findings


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


def test_a_suspected_tumor_gets_fixed_sentences_and_the_model_is_never_asked() -> None:
    """No type can be named for a tumor that could not be outlined (D186)."""
    facts = suspected_card()
    model = FakeModel(reply(["A glioma is present."], ["Glioma."]))
    written = writer(model).write(facts)
    assert model.calls == []
    assert written.fallback is None and written.report.model == LlmReportWriter.name
    assert written.report.impression[0] == UNCERTAIN_NOTICE
    for report in (written.report, MockReportWriter().write(facts).report):
        assert report.findings[0] == (
            "A tumor is suspected, but it could not be outlined in this image."
        )
        assert "A tumor is suspected; its type cannot be determined from this image." in (
            report.impression
        )
        assert not any(claims.names_tumor_type(s) for s in report.sentences())
        assert not any(word in " ".join(report.sentences()) for word in ("%", "None", "confidence"))


def test_the_mock_writer_says_no_outline_for_a_2d_result_from_before_outlines() -> None:
    outlined = MockReportWriter().write(card(input_type=InputType.IMAGE_2D)).report.findings
    assert outlined[0] == "A tumor is outlined in the scan."
    facts = card(input_type=InputType.IMAGE_2D).model_copy(update={"mask_file": None})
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


# ------------------------------------------------------------------ D168 (after the B6 run)
def _drops(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage().split("dropped: ", 1)[1]
        for r in caplog.records
        if "report writer dropped: " in r.getMessage()
    ]


OVERSTATED = "Typically, gliomas are high-grade and aggressive tumors [chunk_0001]."


def test_background_the_cited_passage_does_not_support_is_dropped_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # PASSAGE_TEXT says nothing of gliomas being high-grade or aggressive: 2 of the 5 content
    # words (gliomas, grade) are in it, under 60%.
    model = FakeModel(reply(["A glioma is present."], ["Glioma."], [OVERSTATED, GOOD_BACKGROUND]))
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        report = writer(model).write(card()).report
    assert [b.text for b in report.background] == [
        "Typically, gliomas show heterogeneous enhancement."
    ]
    # also "qualifier_lost": its source sentence says "Some low-grade gliomas" (D169), and so the
    # subject is not the source's (D171-RAG)
    assert _drops(caplog) == [
        "background: unsupported_background, loose_match, qualifier_lost, subject_mismatch"
    ]
    assert all("aggressive" not in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    ("sentence", "supported"),
    [
        # content words: gliomas, show, heterogeneous, enhancement, surrounding (5 of 5)
        ("Typically, gliomas show heterogeneous enhancement surrounding [chunk_0001].", True),
        # gliomas, show, enhancement in the passage; aggressive, lethal not: 3 of 5 = 60%, kept
        ("Typically, gliomas show enhancement, aggressive and lethal [chunk_0001].", True),
        # gliomas, show in the passage; aggressive, lethal, spread not: 2 of 5, dropped
        ("Typically, gliomas show aggressive lethal spread [chunk_0001].", False),
        # stop words and short words do not count: "are", "and", "the", "often", "most"
        ("Typically, the gliomas are often the most heterogeneous [chunk_0001].", True),
    ],
)
def test_background_support_is_sixty_percent_of_content_words(
    sentence: str, supported: bool
) -> None:
    problems = rag_checks.background_problems(
        sentence, ["chunk_0001"], {"chunk_0001": PASSAGE_TEXT}
    )
    assert ("unsupported_background" not in problems) is supported


def test_background_in_a_report_without_a_tumor_is_logged_with_its_rule(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # B6 c20: the model wrote background for a no-tumor card and cited a passage it never got.
    model = FakeModel(
        reply(
            ["No tumor is seen."],
            ["Normal MRI."],
            [
                "Typically, normal brains show no mass [chunk_0612].",
                "In general, a normal scan is reassuring.",
            ],
        )
    )
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        report = writer(model).write(card(label=TumorLabel.NO_TUMOR)).report
    assert report.background == []
    assert [d for d in _drops(caplog) if d.startswith("background")] == [
        "background: no tumor, bad_id",
        "background: no tumor, no_id",
    ]
    assert all("normal" not in r.getMessage().lower() for r in caplog.records)


def test_every_dropped_sentence_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    extra = "In general, gliomas show heterogeneous enhancement on MRI [chunk_0002]."
    model = FakeModel(
        reply(
            ["A glioma is present in the right frontal lobe.", "It shows ring enhancement."],
            ["Is this a glioma?", "Glioma."],
            [GOOD_BACKGROUND, extra, GOOD_BACKGROUND, extra],
        )
    )
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        writer(model).write(card()).report  # noqa: B018
    assert _drops(caplog) == [
        "findings: claim not on the facts card",
        "findings: imaging detail",
        "impression: not a valid sentence",
        "background: more than two",
        "background: more than two",
    ]


def test_every_kept_sentence_ends_with_a_period() -> None:
    model = FakeModel(
        reply(
            ["A glioma is present in the left frontal lobe", "The volume is 24.1 ml;"],
            ["Glioma confirmed by the model!", "Findings are consistent with a glioma,"],
            ["Typically, gliomas show heterogeneous enhancement [chunk_0001]"],
        )
    )
    report = writer(model).write(card()).report
    assert report.findings[:2] == [
        "A glioma is present in the left frontal lobe.",
        "The tumor core volume is 24.1 ml.",
    ]
    assert report.impression[:2] == [
        "Glioma confirmed by the model.",
        "Findings are consistent with a glioma.",
    ]
    assert [b.text for b in report.background] == [
        "Typically, gliomas show heterogeneous enhancement."
    ]
    assert all(s.endswith(".") for s in report.sentences())
    # Uncertain: every sentence but the app's uncertain label (fixed wording, CLAUDE.md) too.
    model = FakeModel(reply(["A tumor is present in the left frontal lobe"], ["Review it"]))
    report = writer(model).write(card(confidence=0.55)).report
    assert report.impression[0] == UNCERTAIN_NOTICE
    assert all(s.endswith(".") for s in report.sentences() if s != UNCERTAIN_NOTICE)


class Warmable(FakeModel):
    def __init__(self, error: Exception | None = None) -> None:
        super().__init__()
        self.error = error
        self.warmed: list[tuple[str, dict[str, Any]]] = []
        self.released: list[str] = []

    def release(self, model: str) -> None:
        self.released.append(model)
        if self.error:
            raise self.error

    def warm(self, model: str, options: Mapping[str, Any]) -> None:
        self.warmed.append((model, dict(options)))
        if self.error:
            raise self.error


def test_warm_loads_the_model_with_the_reports_context_size() -> None:
    model = Warmable()
    assert writer(model).warm() is True
    assert model.warmed == [("llama3.1:8b", {"num_ctx": 4096})]  # the same num_ctx as a report
    assert writer(Warmable(LlmUnavailableError("down"))).warm() is False  # logged, no crash
    assert writer(FakeModel()).warm() is False  # a client that cannot warm


def test_a_model_that_could_not_load_gets_room_and_one_more_try(  # D238
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm_writer, "RETRY_AFTER_S", 0)
    good = reply(["A glioma is present in the left frontal lobe."], ["Findings suggest a glioma."])
    room: list[str] = []
    model = FakeModel(ModelFailedError("HTTP 500"), good)
    one = writer(model)
    one.make_room = lambda: room.append("made")
    assert one.write(card()).fallback is None
    assert room == ["made"] and len(model.calls) == 2

    twice = FakeModel(ModelFailedError("HTTP 500"), ModelFailedError("HTTP 500"))
    assert writer(twice).write(card()).fallback is FallbackReason.MODEL_UNAVAILABLE
    assert len(twice.calls) == 2  # once more, not for ever

    slow = FakeModel(LlmUnavailableError("did not answer in time"))
    assert writer(slow).write(card()).fallback is FallbackReason.MODEL_UNAVAILABLE
    assert len(slow.calls) == 1  # a time limit is not tried again


def test_release_unloads_the_report_model_and_never_raises() -> None:  # D196
    model = Warmable()
    writer(model).release()
    assert model.released == ["llama3.1:8b"]
    writer(Warmable(LlmUnavailableError("down"))).release()  # logged, no crash
    writer(FakeModel()).release()  # a client that cannot release


# ------------------------------------------------------------------ D169 (qualifiers, generalising)
C01_SENTENCE = "Typically, gliomas are high-grade and aggressive tumors [chunk_0043]."
C01_SHORT = (
    "Typically, high-grade gliomas are among the most aggressive primary brain tumors [chunk_0043]."
)


def _real_passage() -> str | None:
    """chunk_0043 of the local library (git-ignored, paper text); None when it is not there or
    is another passage (CI, another build of the library)."""
    path = Path(__file__).resolve().parents[2] / "ml" / "rag" / "chunks.jsonl"
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        chunk = json.loads(line)
        if chunk.get("id") == "chunk_0043":
            title = str(chunk.get("title", ""))
            same_paper = title.startswith("Advances of MR imaging in glioma")
            return str(chunk["text"]) if same_paper else None
    return None


def test_the_c01_sentence_is_dropped_against_its_real_passage() -> None:
    text = _real_passage()
    if text is None:
        pytest.skip("needs the local library (ml/rag/chunks.jsonl, 614-chunk build)")
    passages = {"chunk_0043": text}
    assert rag_checks.background_problems(C01_SENTENCE, ["chunk_0043"], passages) == [
        "loose_match",
        "qualifier_lost",
        "subject_mismatch",  # D171-RAG: "gliomas" for the source's "high-grade gliomas"
    ]
    # D170: a short summary of the 18-word source sentence no longer matches it both ways.
    assert rag_checks.background_problems(C01_SHORT, ["chunk_0043"], passages) == ["loose_match"]
    # Its own source sentence, opened with "Typically," and cited, is kept: built here from the
    # local passage, so no paper text is in the repository.
    source = rag_checks.best_source_sentence(C01_SENTENCE, text).rstrip(".")
    faithful = f"Typically, {source[0].lower()}{source[1:]} [chunk_0043]."
    assert rag_checks.background_problems(faithful, ["chunk_0043"], passages) == []


HGG = "High-grade gliomas grow fast and are among the most aggressive brain tumors in adults."


@pytest.mark.parametrize(
    ("passage_text", "sentence", "problems"),
    [
        # the c01 case in other words: the qualifier moved from the tumor word into the claim
        (HGG, "Typically, gliomas are high-grade and aggressive brain tumors [chunk_0001].",
         ["qualifier_lost", "subject_mismatch"]),
        (HGG, "Typically, high-grade gliomas are among the most aggressive brain tumors "
              "[chunk_0001].", []),
        ("Atypical meningiomas recur more often after surgery.",
         "Typically, meningiomas recur more often after surgery [chunk_0001].",
         ["qualifier_lost", "subject_mismatch"]),
        ("Atypical meningiomas recur more often after surgery.",
         "Typically, atypical meningiomas recur more often after surgery [chunk_0001].", []),
        ("Large pituitary adenomas compress the optic chiasm.",
         "Typically, adenomas compress the optic chiasm [chunk_0001].",
         ["qualifier_lost", "subject_mismatch"]),
        ("Large pituitary adenomas compress the optic chiasm.",
         "Typically, large pituitary adenomas compress the optic chiasm [chunk_0001].", []),
    ],
)  # fmt: skip
def test_a_qualifier_before_the_tumor_word_must_stay_there(
    passage_text: str, sentence: str, problems: list[str]
) -> None:
    passages = {"chunk_0001": passage_text}
    assert rag_checks.background_problems(sentence, ["chunk_0001"], passages) == problems


MENINGIOMA = "Meningiomas show a dural tail. Most meningiomas enhance on contrast MRI."


@pytest.mark.parametrize(
    ("sentence", "problems"),
    [
        # the opening word the prompt requires is not counted
        ("Typically, meningiomas show a dural tail [chunk_0001].", []),
        ("In general, meningiomas show a dural tail [chunk_0001].", []),
        # "most" is in the passage: allowed
        ("Typically, most meningiomas enhance on contrast MRI [chunk_0001].", []),
        # words the passage does not use
        ("Typically, meningiomas always show a dural tail [chunk_0001].", ["overgeneralised"]),
        ("In general, all meningiomas show a dural tail [chunk_0001].", ["overgeneralised"]),
        ("Typically, meningiomas usually show a dural tail [chunk_0001].", ["overgeneralised"]),
        ("In general, meningiomas never lack a dural tail [chunk_0001].", ["overgeneralised"]),
        ("In general, meningiomas commonly show a dural tail [chunk_0001].", ["overgeneralised"]),
        # "Typically" later in the sentence is a generalising word like the others
        ("In general, meningiomas typically show a dural tail [chunk_0001].", ["overgeneralised"]),
    ],
)
def test_generalising_words_need_the_same_word_in_the_passage(
    sentence: str, problems: list[str]
) -> None:
    passages = {"chunk_0001": MENINGIOMA}
    assert rag_checks.background_problems(sentence, ["chunk_0001"], passages) == problems


def test_qualifier_and_generalising_drops_are_logged_by_the_writer(
    caplog: pytest.LogCaptureFixture,
) -> None:
    model = FakeModel(
        reply(
            ["A glioma is present."],
            ["Glioma."],
            [
                "Typically, gliomas always show heterogeneous enhancement [chunk_0001].",
                "Typically, gliomas show no enhancement [chunk_0001].",  # "Some low-grade" lost
                GOOD_BACKGROUND,
            ],
        )
    )
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        report = writer(model).write(card()).report
    assert [b.text for b in report.background] == [
        "Typically, gliomas show heterogeneous enhancement."
    ]
    assert _drops(caplog) == [
        "background: overgeneralised",
        "background: qualifier_lost, subject_mismatch",
    ]


# ------------------------------------------------------------------ D169 (prompt length)
def test_an_over_long_prompt_loses_its_lowest_ranked_passages_first(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The glioma card gets chunk_0001, chunk_0002, chunk_0005 (best first). Too long with 3 and with
    # 2 passages; fits with 1 (the counts are scripted).
    passage_1 = "Typically, gliomas show heterogeneous enhancement [chunk_0001]."
    cites_dropped = "In general, gliomas show heterogeneous enhancement [chunk_0002]."
    model = FakeModel(
        reply(["A glioma is present."], ["Glioma."], [passage_1, cites_dropped]),
        tokens=[MAX_PROMPT_TOKENS + 300, MAX_PROMPT_TOKENS + 1, MAX_PROMPT_TOKENS],
    )
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        written = writer(model).write(card())
    sent = model.calls[0][1][1]["content"]
    assert "[chunk_0001]" in sent
    assert "[chunk_0002]" not in sent and "[chunk_0005]" not in sent
    assert written.fallback is None
    trims = [r.getMessage() for r in caplog.records if "prompt_trimmed" in r.getMessage()]
    assert trims == [
        f"report writer prompt_trimmed: {MAX_PROMPT_TOKENS + 300} tokens "
        f"(limit {MAX_PROMPT_TOKENS}); 2 passages left",
        f"report writer prompt_trimmed: {MAX_PROMPT_TOKENS + 1} tokens "
        f"(limit {MAX_PROMPT_TOKENS}); 1 passages left",
    ]
    assert model.counted == 3
    # background may cite only what was sent
    assert [b.source for b in written.report.background] == ["chunk_0001"]
    assert "background: bad_id" in _drops(caplog)


def test_the_limit_leaves_room_for_the_whole_reply() -> None:
    assert MAX_PROMPT_TOKENS == 4096 - 400 == 3696


def test_a_prompt_that_never_fits_is_never_sent() -> None:
    model = FakeModel(tokens=[MAX_PROMPT_TOKENS + 1] * 5)
    written = writer(model).write(card())
    assert model.calls == []  # nothing sent
    assert written.fallback is FallbackReason.MODEL_UNAVAILABLE and not written.test_fault


def test_a_prompt_that_cannot_be_counted_is_never_sent() -> None:
    class Uncountable(FakeModel):
        def prompt_tokens(self, model: str, messages: Sequence[Mapping[str, str]]) -> int:
            raise UnsupportedTokenizerError("not the llama3 tokenizer")

    model = Uncountable()
    written = writer(model).write(card())
    assert model.calls == []
    assert written.fallback is FallbackReason.MODEL_UNAVAILABLE


# ------------------------------------------------------------------ D170 (review of the GPU run)
CARDS = {
    c["id"]: c["card"]
    for c in json.loads(
        (Path(__file__).resolve().parents[2] / "ml" / "rag" / "cards.json").read_text("utf-8")
    )
}


def synthetic(card_id: str) -> FactsCard:
    data = dict(CARDS[card_id])
    three_d = data["tumor_present"] and data["input_type"] == "3d_volume"
    data["mask_file"] = MASK if three_d else None
    return FactsCard.model_validate_json(json.dumps(data))


TYPE_AS_FACT = [
    "The tumor is a glioma.",
    "A meningioma is present.",
    "The tumor is a pituitary.",
    "The appearance suggests a glioma.",  # the model's own hedge goes too; the app's is used
]


@pytest.mark.parametrize("card_id", ["c07", "c16", "c21", "c26", "c34", "c36"])
def test_an_uncertain_result_never_states_the_tumor_type_as_fact(
    card_id: str, caplog: pytest.LogCaptureFixture
) -> None:
    facts = synthetic(card_id)
    kind = facts.tumor_type
    assert kind is not None and kind.uncertain and kind.confidence is not None
    model = FakeModel(
        reply([*TYPE_AS_FACT, "A tumor is present."], ["Glioma identified.", "Tumor."])
    )
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        report = writer(model).write(facts).report
    name = {"glioma": "a glioma", "meningioma": "a meningioma", "pituitary": "a pituitary tumor"}[
        kind.label.value
    ]
    percent = int(kind.confidence * 100 + 1e-6)
    assert f"The appearance suggests {name} (model confidence {percent}%)." in report.findings
    assert report.impression[:2] == [UNCERTAIN_NOTICE, f"The result suggests {name}."]
    named = [s for s in report.sentences() if claims.names_tumor_type(s)]
    assert all(s.startswith(("The appearance suggests", "The result suggests")) for s in named)
    assert "A tumor is present." in report.findings
    assert _drops(caplog).count("findings: tumor type stated as fact (uncertain)") == 4
    assert "impression: tumor type stated as fact (uncertain)" in _drops(caplog)


def test_a_certain_result_keeps_the_models_type_sentence() -> None:
    model = FakeModel(reply(["The tumor is a glioma."], ["Glioma identified."]))
    report = writer(model).write(card()).report
    assert report.findings[0] == "The tumor is a glioma."
    assert report.impression[0] == "Glioma identified."


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("The tumor is a pituitary.", "The tumor is a pituitary tumor."),
        ("Pituitary in the midline.", "Pituitary tumor in the midline."),
        ("A pituitary adenoma is present.", "A pituitary adenoma is present."),
        ("The pituitary tumor is in the midline.", "The pituitary tumor is in the midline."),
    ],
)
def test_pituitary_is_always_a_pituitary_tumor(written: str, shown: str) -> None:
    facts = card(label=TumorLabel.PITUITARY, hemisphere=Hemisphere.MIDLINE, regions=())
    report = writer(FakeModel(reply([written], ["Review."]))).write(facts).report
    assert report.findings[0] == shown


def test_a_2d_report_uses_the_apps_volume_sentence_only(caplog: pytest.LogCaptureFixture) -> None:
    model = FakeModel(
        reply(["A glioma is present.", "The volume cannot be measured on this image."], ["Glioma."])
    )
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        report = writer(model).write(card(input_type=InputType.IMAGE_2D)).report
    volume = [s for s in report.findings if "volume" in s.lower()]
    assert volume == ["The volume cannot be measured on a 2D image."]
    assert "findings: volume on a 2D image (the app's sentence)" in _drops(caplog)


def test_duplicates_in_a_section_are_dropped_and_the_apps_sentence_kept(
    caplog: pytest.LogCaptureFixture,
) -> None:
    model = FakeModel(
        reply(
            ["No tumor is seen.", "No tumor is present."], ["No tumor.", "No tumor is identified."]
        )
    )
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        report = writer(model).write(card(label=TumorLabel.NO_TUMOR)).report
    assert report.findings == [NO_TUMOR_FINDING]  # "No tumor detected by the model."
    assert report.impression == ["No tumor.", *NO_TUMOR_IMPRESSION]
    assert _drops(caplog).count("findings: duplicate") == 2
    assert _drops(caplog).count("impression: duplicate") == 1
    # A tumor report: the second of two near-identical model sentences goes.
    model = FakeModel(reply(["A glioma is present.", "A glioma is seen."], ["Glioma."]))
    report = writer(model).write(card()).report
    assert report.findings[:2] == [
        "A glioma is present.",
        "A tumor is outlined in the left hemisphere.",
    ]


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("No tumor is seen.", "No tumor is present.", True),
        ("The volume is 24.1 ml.", "The outlined volume is 24.1 ml.", True),
        ("The volume is 24.1 ml.", "The volume is 24.0 ml.", False),  # numbers differ
        ("A tumor is seen.", "No tumor is seen.", False),
        (
            "The glioma is in the left frontal lobe.",
            "The glioma is in the right frontal lobe.",
            False,
        ),
    ],
)
def test_near_duplicates(a: str, b: str, same: bool) -> None:
    assert llm_writer._same(llm_writer._signature(a), llm_writer._signature(b)) is same


HGG_LONG = (
    "High-grade gliomas (HGGs) are among the most aggressive and lethal primary brain tumors, "
    "posing significant diagnostic challenges."
)


@pytest.mark.parametrize(
    ("passage_text", "sentence", "problem"),
    [
        # 2a, B6 c16: the meaning drifts from the one source sentence
        (HGG_LONG, "Typically, gliomas are high-grade gliomas (HGGs) [chunk_0001].", "loose_match"),
        # 2b: the source sentence refers back ("these tumors")
        (
            "Glioblastomas are common. These tumors remain difficult to treat due to their "
            "infiltrative nature.",
            "In general, gliomas remain difficult to treat due to their infiltrative nature "
            "[chunk_0001].",
            "refers_back",
        ),
        # 2c: the subset ("cystic") is made general
        (
            "Cystic pituitary adenomas present as masses with a fluid level.",
            "Typically, pituitary adenomas often present as cystic masses [chunk_0001].",
            "qualifier_lost",
        ),
        (
            "Recurrent meningiomas grow faster after surgery.",
            "Typically, meningiomas grow faster after surgery [chunk_0001].",
            "qualifier_lost",
        ),
    ],
)
def test_background_must_match_one_source_sentence_faithfully(
    passage_text: str, sentence: str, problem: str
) -> None:
    problems = rag_checks.background_problems(
        sentence, ["chunk_0001"], {"chunk_0001": passage_text}
    )
    assert problem in problems


def test_a_close_match_in_both_directions_is_kept() -> None:
    passages = {"chunk_0001": HGG_LONG}
    close = (
        "Typically, high-grade gliomas (HGGs) are among the most aggressive and lethal primary "
        "brain tumors, posing significant diagnostic challenges [chunk_0001]."
    )
    assert rag_checks.background_problems(close, ["chunk_0001"], passages) == []


@pytest.mark.parametrize(
    "sentence",
    [
        "Typically, meningiomas arise at the convexity.",
        "Typically, meningiomas arise along the cerebral convexities.",
        "In general, meningiomas attach to the falx.",
        "Typically, meningiomas arise near the tentorium.",
        "In general, meningiomas occur at the skull base.",
        "Typically, adenomas grow from the sella.",
        "Typically, adenomas are sellar masses.",
        "In general, parasellar extension occurs.",
        "Typically, adenomas invade the cavernous sinus.",
        "Typically, adenomas show suprasellar growth.",
        "In general, cerebellopontine angle tumors are schwannomas.",
        "Typically, meningiomas arise in the olfactory groove.",
    ],
)
def test_places_around_the_brain_are_place_words(sentence: str) -> None:
    assert claims.names_place_word(sentence)


def test_c24_background_with_a_place_is_dropped(caplog: pytest.LogCaptureFixture) -> None:
    text = "Meningiomas commonly arise along the cerebral convexity."
    chunks = [dict(c, text=text) if c["id"] == "chunk_0003" else c for c in CHUNKS]

    class Ranked:
        def rank(self, embedding: list[float], topics: frozenset[str] | None, n: int) -> list[str]:
            return [c["id"] for c in chunks if not topics or c["topic"] in topics][:n]

    lib = search.Library(chunks, Ranked(), lambda t: [1.0])
    model = FakeModel(
        reply(
            ["A meningioma is present."],
            ["Meningioma."],
            ["Typically, meningiomas commonly arise along the cerebral convexity [chunk_0003]."],
        )
    )
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        report = writer(model, lambda: lib).write(synthetic("c24")).report
    assert report.background == []
    assert "background: place word" in _drops(caplog)


# ------------------------------------------------------------------ D171-RAG (subject, It/This)
def _real_chunk(cid: str, title_start: str) -> str | None:
    """A passage of the local library (git-ignored, paper text); None in CI or another build."""
    path = Path(__file__).resolve().parents[2] / "ml" / "rag" / "chunks.jsonl"
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        chunk = json.loads(line)
        if chunk.get("id") == cid:
            return (
                str(chunk["text"]) if str(chunk.get("title", "")).startswith(title_start) else None
            )
    return None


def test_the_two_sentences_of_the_rerun_are_dropped_against_their_real_passages() -> None:
    hgg = _real_chunk("chunk_0043", "Advances of MR imaging in glioma")
    pit = _real_chunk("chunk_0447", "Imaging of pituitary tumors")
    if hgg is None or pit is None:
        pytest.skip("needs the local library (ml/rag/chunks.jsonl, 614-chunk build)")
    # The rerun's sentences, built here from the local passages, so no paper text is in the repo.
    hgg_source = rag_checks.best_source_sentence("high-grade gliomas aggressive lethal", hgg)
    claim = hgg_source[hgg_source.index("high-grade gliomas (HGGs)") :].rstrip(".")
    redefined = claim.replace("(HGGs) are", "(HGGs) that are")
    c16 = f"Typically, gliomas are {redefined} [chunk_0043]."
    found = rag_checks.background_problems(c16, ["chunk_0043"], {"chunk_0043": hgg})
    assert {"redefinition", "subject_mismatch"} <= set(found)
    faithful = f"Typically, {claim} [chunk_0043]."  # the source's own subject: kept
    assert rag_checks.background_problems(faithful, ["chunk_0043"], {"chunk_0043": hgg}) == []
    # The pituitary sentence: its source sentence is "half of them" (the macroadenomas before).
    half = rag_checks.best_source_sentence("approximately half fluid level cyst hemorrhage", pit)
    tail = half[0].lower() + half[1:].split(" (")[0].replace(" has ", " have ")
    pituitary = (
        f"In general, pituitary adenomas often present as cystic masses, and {tail} [chunk_0447]."
    )
    found = rag_checks.background_problems(pituitary, ["chunk_0447"], {"chunk_0447": pit})
    assert "refers_back" in found
    alone = "Typically, pituitary adenomas often present as cystic masses [chunk_0447]."
    assert "subject_mismatch" in rag_checks.background_problems(
        alone, ["chunk_0447"], {"chunk_0447": pit}
    )


MACRO = (
    "Lactotroph macroadenomas often show cystic change. About half of them contain a fluid level "
    "from bleeding."
)


@pytest.mark.parametrize(
    ("passage_text", "sentence", "problems"),
    [
        # 1: the subject lost the source subject's qualifier, and "X are <qualifier> X"
        (HGG, "Typically, gliomas are high-grade gliomas that grow fast [chunk_0001].",
         {"redefinition", "subject_mismatch"}),
        (HGG, "Typically, high-grade gliomas grow fast [chunk_0001].", set()),
        # a qualifier the source subject does not have is not added either
        (HGG, "Typically, large high-grade gliomas grow fast [chunk_0001].",
         {"subject_mismatch"}),
        # 2: another tumor word as subject (the source is about macroadenomas)
        (MACRO, "Typically, pituitary adenomas often show cystic change [chunk_0001].",
         {"subject_mismatch"}),
        (MACRO, "Typically, macroadenomas often show cystic change [chunk_0001].", set()),
        # 2: "half of them" refers back to the sentence before
        (MACRO, "In general, about half of macroadenomas contain a fluid level from bleeding "
                "[chunk_0001].", {"refers_back"}),
    ],
)  # fmt: skip
def test_the_subject_must_be_the_source_subject(
    passage_text: str, sentence: str, problems: set[str]
) -> None:
    found = rag_checks.background_problems(sentence, ["chunk_0001"], {"chunk_0001": passage_text})
    assert set(found) & {"redefinition", "subject_mismatch", "refers_back"} == problems


@pytest.mark.parametrize(
    ("sentence", "subject"),
    [
        ("Typically, gliomas are high-grade gliomas [chunk_0001].", "gliomas"),
        ("Meningiomas typically appear as lobular masses.", "Meningiomas"),
        ("In the context of glial tumors, high-grade gliomas (HGGs) are aggressive.",
         "high-grade gliomas (HGGs)"),
        ("Approximately half of them has a fluid level.", "Approximately half of them"),
        ("Large pituitary adenomas compress the optic chiasm.", "Large pituitary adenomas"),
        ("No verb here at all.", None),
    ],
)  # fmt: skip
def test_the_subject_is_before_the_first_verb(sentence: str, subject: str | None) -> None:
    parsed = rag_checks.sentence_subject(sentence)
    assert (parsed[0] if parsed else None) == subject


@pytest.mark.parametrize(
    ("sentence", "rewritten"),
    [
        ("It is located in the left lobe.", "The tumor is located in the left lobe."),
        ("It involves the frontal lobe.", "The tumor involves the frontal lobe."),
        ("This mass lies in the midline.", "The tumor lies in the midline."),
        ("This tumor is in the left hemisphere.", "The tumor is in the left hemisphere."),
        ("This is consistent with a glioma.", "The tumor is consistent with a glioma."),
        ("This finding is common.", None),
        ("This, however, is rare.", None),
    ],
)  # fmt: skip
def test_it_or_this_becomes_the_tumor(sentence: str, rewritten: str | None) -> None:
    assert llm_writer._the_tumor(sentence) == rewritten


def test_a_sentence_after_a_dropped_one_does_not_open_with_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    model = FakeModel(
        reply(
            # the first is dropped (imaging detail), so "This finding" cannot be rewritten and is
            # dropped too, and "It" after it is written about "The tumor"
            ["The tumor shows ring enhancement.", "This finding is common.", "It is a glioma."],
            ["It is a glioma."],  # nothing dropped before it: kept as written
        )
    )
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        report = writer(model).write(card()).report
    assert report.findings[0] == "The tumor is a glioma."
    # the model's sentences only: the app's own "It involves the ..." follows its own sentence
    assert "It is a glioma." not in report.findings
    assert "This finding is common." not in report.findings
    assert report.impression[0] == "It is a glioma."
    assert "findings: points to a dropped sentence" in _drops(caplog)


def test_c26_it_after_the_dropped_type_sentence_names_the_tumor() -> None:
    facts = synthetic("c26")
    region = (facts.regions or [Region.FRONTAL_LOBE])[0].value
    model = FakeModel(
        reply(["The tumor is a meningioma.", f"It is located in the {region}."], ["Tumor."])
    )
    report = writer(model).write(facts).report
    assert f"The tumor is located in the {region}." in report.findings
    assert f"It is located in the {region}." not in report.findings


def test_without_a_tumor_it_after_a_dropped_sentence_is_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    model = FakeModel(reply(["The scan shows no enhancement.", "It is normal."], ["Normal MRI."]))
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        report = writer(model, lambda: library()).write(card(label=TumorLabel.NO_TUMOR)).report
    assert report.findings == [NO_TUMOR_FINDING]
    assert "findings: points to a dropped sentence" in _drops(caplog)


# ------------------------------------------------------------------ D178 (tumor core volume)
@pytest.mark.parametrize(
    "said",
    [
        "The volume is 24.1 ml.",
        "The tumor volume is 24.1 ml.",
        "A glioma of 24.1 ml is present.",
        "The total lesion volume is large.",
    ],
)
def test_a_3d_volume_is_always_the_apps_tumor_core_sentence(
    said: str, caplog: pytest.LogCaptureFixture
) -> None:
    model = FakeModel(reply(["A glioma is present.", said], ["Glioma.", said]))
    with caplog.at_level(logging.INFO, logger="app.reports.llm_writer"):
        report = writer(model).write(card()).report
    volume = [s for s in report.sentences() if "volume" in s.lower() or " ml" in s]
    assert volume == ["The tumor core volume is 24.1 ml."]
    assert _drops(caplog).count("findings: volume (the app's tumor core sentence)") == 1
    assert "impression: volume (the app's tumor core sentence)" in _drops(caplog)


def test_the_fallback_says_tumor_core_volume_too() -> None:
    report = MockReportWriter(deliberate_faults=False).write(card()).report
    assert "The tumor core volume is 24.1 ml." in report.findings
    assert not any("outlined volume" in s for s in report.findings)


# ------------------------------------------------------------------ the raw draft (D200)


def stored_draft(model: FakeModel, facts: FactsCard | None = None) -> StoredReport:
    return build_report(writer(model), MockReportChecker(), facts or card(), unused_mask())


def test_the_raw_draft_keeps_every_sentence_with_what_became_of_it() -> None:
    model = FakeModel(
        reply(
            [
                "A glioma is present in the right frontal lobe.",
                "It is in the left frontal lobe",
                "The volume is 90 ml.",
                "Contrast enhancement is seen.",
            ],
            ["Findings are consistent with a glioma.", "Findings are consistent with a glioma."],
            [GOOD_BACKGROUND, "Gliomas are often in the frontal lobe [chunk_0001]."],
        )
    )
    stored = stored_draft(model)
    raw = stored.raw_draft
    assert raw is not None and raw.usable and not raw.retried
    assert json.loads(raw.reply)["findings"][2] == "The volume is 90 ml."
    rows = [(s.section, s.fate.value, s.reason, s.check and s.check.status.value)
            for s in raw.sentences]  # fmt: skip
    assert rows[:6] == [
        ("findings", "removed", "claim not on the facts card", "contradicted"),
        ("findings", "reworded", None, "verified"),
        ("findings", "removed", "volume (the app's tumor core sentence)", "contradicted"),
        ("findings", "removed", "imaging detail", "no_location_claim"),
        ("impression", "kept", None, "no_location_claim"),
        ("impression", "removed", "duplicate", "no_location_claim"),
    ]
    assert raw.sentences[1].final == "The tumor is in the left frontal lobe."
    assert [(s.section, s.fate.value, s.check) for s in raw.sentences[6:]] == [
        ("background", "kept", None),
        ("background", "removed", None),
    ]
    finals = [*stored.report.sentences(), *(b.text for b in stored.report.background)]
    assert all((s.final in finals) for s in raw.sentences if s.final)
    assert StoredReport.model_validate_json(stored.model_dump_json()) == stored


def test_an_unusable_reply_is_kept_with_the_fallback() -> None:
    raw = stored_draft(FakeModel("no json", "still \ud800 none")).raw_draft
    assert raw is not None
    assert (raw.reply, raw.usable, raw.retried, raw.sentences) == ("still ? none", False, True, [])


def test_no_draft_without_an_answer() -> None:
    assert stored_draft(FakeModel(LlmUnavailableError("down"))).raw_draft is None
    assert stored_draft(FakeModel(), suspected_card()).raw_draft is None


def test_a_draft_that_breaks_every_rule_does_not_cost_the_report() -> None:
    findings = [
        "x" * 5000,
        "A left-sided mass " + "of a kind " * 60 + "is seen.",
        "The volume is 99999999999 ml.",
        "Bad \ud800 character\x00.",
        *["The tumor is on the right."] * 300,
    ]
    stored = stored_draft(FakeModel(reply(findings, ["Glioma."])))
    raw = stored.raw_draft
    assert raw is not None
    assert len(raw.sentences) == 200 and raw.sentences_left_out > 0
    assert len(raw.sentences[0].text) == 4000
    assert raw.sentences[0].check is None and raw.sentences[1].check is None
    if stored.fallback:
        assert all(s.fate.value == "removed" for s in raw.sentences)
    assert StoredReport.model_validate_json(stored.model_dump_json()) == stored


def test_the_raw_text_is_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    stored_draft(FakeModel(reply(["A tumor is in the right occipital lobe."], ["Glioma."])))
    assert "occipital" not in caplog.text


def test_a_report_from_before_the_draft_still_opens() -> None:
    stored = stored_draft(FakeModel(reply(["A glioma is present."], ["Glioma."])))
    old = json.loads(stored.model_dump_json())
    del old["raw_draft"]
    assert StoredReport.model_validate_json(json.dumps(old)).raw_draft is None


def test_the_models_used_are_recorded_and_never_cost_the_report() -> None:  # D221
    model = FakeModel()
    subject = writer(model)
    assert subject.runtime() == {}  # a client that cannot say

    def loaded(names: Sequence[str]) -> list[LoadedModel]:
        return [LoadedModel(names[0], "ab" * 32, "cuda and cpu")]

    model.loaded = loaded  # type: ignore[attr-defined]
    assert subject.runtime() == {
        "device": "cuda and cpu",
        "files": [{"model": "llama3.1:8b", "sha256": "ab" * 32}],
    }

    def gone(names: Sequence[str]) -> list[LoadedModel]:
        raise LlmUnavailableError("stopped")

    model.loaded = gone  # type: ignore[attr-defined]
    assert subject.runtime() == {}
