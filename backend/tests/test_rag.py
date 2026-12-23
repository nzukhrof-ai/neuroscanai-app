"""The shared RAG code (app/rag, D161-D163): the search rules, the frozen prompt and the checks.

No Ollama and no index here: the vector search is a fake that ranks by a fixed order, so these
tests run in CI. The real index is tested by the 38-card run (docs/progress.md).
"""

import json
from typing import Any

import pytest

from app.inference.contract import Hemisphere, Region
from app.rag import checks, prompt, search
from app.schemas.scans import DISCLAIMER


def card(
    label: str = "glioma",
    *,
    uncertain: bool = False,
    hemisphere: str | None = "left",
    regions: list[str] | None = None,
    input_type: str = "3d_volume",
    volume_ml: float | None = 24.1,
) -> dict[str, Any]:
    present = label != "no_tumor"
    return {
        "input_type": input_type,
        "is_brain_mri": True,
        "tumor_present": present,
        "tumor_type": {"label": label, "confidence": 0.93, "uncertain": uncertain},
        "hemisphere": hemisphere if present else None,
        "regions": (["frontal lobe"] if regions is None else regions) if present else [],
        "volume_ml": volume_ml if present else None,
    }


# ---------------------------------------------------------------- the frozen prompt (D162)


def test_prompt_fingerprint_is_the_frozen_one() -> None:
    assert prompt.prompt_fingerprint() == prompt.FROZEN_FINGERPRINT == "5d3b76e0b6f6"


def test_prompt_holds_only_the_card_and_the_passages() -> None:
    passages = [{"id": "chunk_0001", "text": "Gliomas typically enhance."}]
    messages = prompt.messages_for(card(), passages)
    assert [m["role"] for m in messages] == ["system", "user"]
    user = messages[1]["content"]
    assert json.dumps(card(), indent=1) in user
    assert "[chunk_0001] Gliomas typically enhance." in user


def test_prompt_sides_are_the_app_hemispheres() -> None:
    assert set(prompt.SIDES) == {h.value for h in Hemisphere} - {"cannot_verify"}


# ---------------------------------------------------------------- the card search (D161)


@pytest.mark.parametrize("label", ["glioma", "meningioma", "pituitary"])
def test_card_query_comes_from_the_tumor_type_alone(label: str) -> None:
    left = search.card_query(card(label, hemisphere="left", regions=["frontal lobe"]))
    right = search.card_query(card(label, hemisphere="right", regions=["cerebellum", "insula"]))
    flat = search.card_query(card(label, input_type="2d_image", hemisphere="cannot_verify"))
    assert left == right == flat
    assert left is not None
    query, topics = left
    search.assert_no_location(query)
    assert topics == [label, "who2021", "reporting", "general"]
    assert "anatomy" not in topics and "lookalike" not in topics


@pytest.mark.parametrize("label", ["glioma", "meningioma", "pituitary"])
def test_uncertain_result_gets_the_same_search(label: str) -> None:
    """The look-alike slot was dropped: its passage was rated useless (D161)."""
    assert search.card_query(card(label, uncertain=True)) == search.card_query(card(label))


def test_no_tumor_is_not_searched() -> None:
    assert search.card_query(card("no_tumor")) is None
    assert search.search_card(make_library(), card("no_tumor")) == []


@pytest.mark.parametrize(
    "query",
    ["glioma left frontal lobe", "meningioma on the Right", "midline", "sellar region mass"],
)
def test_a_query_naming_a_place_is_refused(query: str) -> None:
    with pytest.raises(search.LocationInQueryError):
        search.assert_no_location(query)


# ---------------------------------------------------------------- the hybrid search


def chunk(cid: str, paper: str, topic: str, text: str) -> dict[str, Any]:
    return {"id": cid, "file": paper, "topic": topic, "title": paper, "year": 2024, "page": 1,
            "text": text}  # fmt: skip


CHUNKS = [
    chunk("chunk_0001", "glioma_01.pdf", "glioma", "glioma enhancement necrosis edema"),
    chunk("chunk_0002", "glioma_01.pdf", "glioma", "glioma infiltrative white matter enhancement"),
    chunk("chunk_0003", "glioma_01.pdf", "glioma", "glioma necrosis typical appearance"),
    chunk("chunk_0004", "glioma_02.pdf", "glioma", "glioma grading WHO"),
    chunk("chunk_0005", "anatomy_01.pdf", "anatomy", "glioma frontal lobe anatomy enhancement"),
    chunk("chunk_0006", "report_01.pdf", "reporting", "structured report wording"),
]


class FakeVectors:
    """Ranks every chunk of the wanted topics in a fixed order and records what it was asked."""

    def __init__(self, order: list[str]) -> None:
        self.order = order
        self.calls: list[tuple[list[float], frozenset[str] | None, int]] = []

    def rank(self, embedding: list[float], topics: frozenset[str] | None, n: int) -> list[str]:
        self.calls.append((embedding, topics, n))
        by_id = {c["id"]: c for c in CHUNKS}
        return [i for i in self.order if not topics or by_id[i]["topic"] in topics][:n]


def make_library(order: list[str] | None = None) -> search.Library:
    vectors = FakeVectors(order or [c["id"] for c in reversed(CHUNKS)])
    return search.Library(CHUNKS, vectors, lambda text: [float(len(text))])


def test_rrf_merge_rewards_agreement() -> None:
    merged = search.rrf_merge([["a", "b", "c"], ["b", "c", "a"]])
    assert [cid for cid, _ in merged] == ["b", "a", "c"]
    assert merged[0][1] == pytest.approx(1 / 62 + 1 / 61)


def test_retrieve_keeps_at_most_two_chunks_per_paper_and_the_topics() -> None:
    library = make_library()
    hits = library.retrieve("glioma enhancement necrosis", k=4, topics=["glioma", "reporting"])
    papers = [h["file"] for h in hits]
    assert papers.count("glioma_01.pdf") <= 2
    assert all(h["topic"] in {"glioma", "reporting"} for h in hits)
    assert "chunk_0005" not in {h["id"] for h in hits}  # anatomy is not a wanted topic
    assert all(isinstance(h["score"], float) for h in hits)


def test_query_is_embedded_with_the_search_prefix() -> None:
    seen: list[str] = []

    def embed(text: str) -> list[float]:
        seen.append(text)
        return [0.0]

    library = search.Library(CHUNKS, FakeVectors([]), embed)
    library.retrieve("glioma", topics=["glioma"])
    assert seen == ["search_query: glioma"]


def test_search_card_uses_the_type_query() -> None:
    vectors = FakeVectors([c["id"] for c in CHUNKS])
    library = search.Library(CHUNKS, vectors, lambda text: [0.0])
    hits = search.search_card(library, card("glioma"))
    assert 0 < len(hits) <= search.K
    assert vectors.calls[0][1] == frozenset({"glioma", "who2021", "reporting", "general"})


# ---------------------------------------------------------------- the checks


def test_check_lists_match_the_app() -> None:
    assert [r.value for r in Region] == checks.REGIONS
    assert checks.DISCLAIMER == DISCLAIMER


def test_parse_report_refuses_bad_json_and_bad_shape() -> None:
    assert checks.parse_report("not json") == (None, False)
    assert checks.parse_report('{"findings": "one string"}') == (None, False)
    report, ok = checks.parse_report('{"findings": ["a"], "impression": ["b"], "sources": []}')
    assert ok and report is not None and report["background"] == []


def test_check_report_counts_copied_and_invented_locations() -> None:
    report = {
        "findings": ["A glioma is seen in the left frontal lobe.", "It reaches the right insula."],
        "impression": ["Glioma, 24.1 ml."],
        "sources": ["chunk_9999"],
        "background": [],
    }
    result = checks.check_report(card(), report, passage_ids=["chunk_0001"])
    assert result["locations_copied"] == 2  # left, frontal lobe
    assert result["locations_invented"] == 2  # right, insula
    assert result["volume_ok"] is True
    assert result["sources_invalid"] == 1


def test_background_problems() -> None:
    text = {"chunk_0001": "Gliomas typically show enhancement and surrounding edema."}
    ids = ["chunk_0001"]
    good = "Typically, gliomas show enhancement and surrounding edema [chunk_0001]."
    assert checks.background_problems(good, ids, text) == []
    assert "bad_id" in checks.background_problems("Typically gliomas enhance [chunk_0002].", ids)
    assert "place_word" in checks.background_problems(
        "Typically gliomas sit in the frontal lobe [chunk_0001].", ids
    )
    assert "start" in checks.background_problems("Gliomas enhance [chunk_0001].", ids)


def test_finalize_keeps_only_cited_valid_background() -> None:
    text = {"chunk_0001": "Gliomas typically show enhancement and surrounding edema."}
    report = {
        "findings": ["A glioma is seen."],
        "impression": ["Glioma."],
        "background": [
            "Typically, gliomas show enhancement and surrounding edema [chunk_0001].",
            "Typically gliomas sit on the left [chunk_0001].",
        ],
        "sources": ["chunk_0001", "chunk_0002"],
    }
    final = checks.finalize(card(uncertain=True), report, "llama3.1:8b", ["chunk_0001"], text)
    assert final["background"] == [report["background"][0]]
    assert final["sources"] == ["chunk_0001"]
    assert prompt.UNCERTAIN_LINE in final["impression"]
