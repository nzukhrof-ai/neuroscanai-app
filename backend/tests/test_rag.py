"""The shared RAG code (app/rag, D161-D163): the search rules, the frozen prompt and the checks.

No Ollama and no index here: the vector search is a fake that ranks by a fixed order, so these
tests run in CI. The real index is tested by the 38-card run (docs/progress.md).
"""

import json
from pathlib import Path
from typing import Any

import numpy as np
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
    assert prompt.prompt_fingerprint() == prompt.FROZEN_FINGERPRINT == "52d919ef151c"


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


# ------------------------------------------------------------------ the vectors file (D165)
MODEL = "nomic-embed-text"
UNIT: dict[str, list[float]] = {
    "chunk_0001": [1, 0, 0],
    "chunk_0002": [0.9, 0.1, 0],
    "chunk_0003": [0, 1, 0],
    "chunk_0004": [0, 0.8, 0.6],
    "chunk_0005": [0.7, 0, 0.7],
    "chunk_0006": [0, 0, 1],
}


def write_index(folder: Path, chunks: list[dict[str, Any]] | None = None) -> Path:
    chunks = chunks or CHUNKS
    chunks_file = folder / search.CHUNKS_FILE
    chunks_file.write_text("".join(json.dumps(c) + "\n" for c in chunks), encoding="utf-8")
    ids = [c["id"] for c in chunks]
    search.write_vectors(
        folder / search.VECTORS_FILE, ids, [UNIT[i] for i in ids], MODEL, chunks_file
    )
    return folder


def open_vectors(folder: Path, model: str = MODEL) -> search.VectorFile:
    chunks_file = folder / search.CHUNKS_FILE
    chunks = search.read_chunks(chunks_file)
    return search.VectorFile(folder / search.VECTORS_FILE, chunks, chunks_file, model)


def test_vector_file_ranks_by_exact_cosine_and_filters_topics(tmp_path: Path) -> None:
    vectors = open_vectors(write_index(tmp_path))
    assert vectors.rank([2.0, 0.0, 0.0], None, 3) == ["chunk_0001", "chunk_0002", "chunk_0005"]
    assert vectors.rank([0.0, 0.1, 1.0], frozenset({"glioma"}), 2) == ["chunk_0004", "chunk_0003"]
    assert vectors.rank([0.0, 0.0, 0.0], None, 3) == []


def test_vector_file_refuses_another_embedding_model(tmp_path: Path) -> None:
    write_index(tmp_path)
    with pytest.raises(search.IndexMismatchError, match="embedding model"):
        open_vectors(tmp_path, model="mxbai-embed-large")


def test_vector_file_refuses_a_changed_chunk_file(tmp_path: Path) -> None:
    write_index(tmp_path)
    chunks_file = tmp_path / search.CHUNKS_FILE
    chunks_file.write_text(chunks_file.read_text(encoding="utf-8").replace("glioma", "Glioma"),
                           encoding="utf-8")  # fmt: skip
    with pytest.raises(search.IndexMismatchError, match=r"another chunks\.jsonl"):
        open_vectors(tmp_path)


def test_vector_file_refuses_other_ids_or_shapes(tmp_path: Path) -> None:
    chunks_file = write_index(tmp_path) / search.CHUNKS_FILE
    ids = [c["id"] for c in CHUNKS]
    search.write_vectors(tmp_path / search.VECTORS_FILE, list(reversed(ids)),
                         [UNIT[i] for i in ids], MODEL, chunks_file)  # fmt: skip
    with pytest.raises(search.IndexMismatchError, match="other chunk ids"):
        open_vectors(tmp_path)
    with pytest.raises(ValueError, match="one vector per chunk"):
        search.write_vectors(tmp_path / "x.npz", ids, [[1.0, 0.0]], MODEL, chunks_file)


def test_vector_file_refuses_a_damaged_file_and_pickles(tmp_path: Path) -> None:
    write_index(tmp_path)
    vectors_file = tmp_path / search.VECTORS_FILE
    vectors_file.write_bytes(b"not a numpy file")
    with pytest.raises(search.IndexMismatchError, match="cannot be read"):
        open_vectors(tmp_path)
    # An object array can only be read with pickle, which the loader never allows.
    with open(vectors_file, "wb") as f:
        np.savez(
            f,
            ids=np.array([{"x": 1}], dtype=object),
            vectors=np.zeros((1, 3)),
            meta=np.asarray("{}"),
        )
    with pytest.raises(search.IndexMismatchError, match="cannot be read"):
        open_vectors(tmp_path)


def test_query_of_another_length_is_refused(tmp_path: Path) -> None:
    vectors = open_vectors(write_index(tmp_path))
    with pytest.raises(search.IndexMismatchError, match="another length"):
        vectors.rank([1.0, 0.0], None, 3)


def test_library_open_needs_both_files_and_searches(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        search.Library.open(tmp_path, MODEL, lambda text: [1.0, 0.0, 0.0])
    write_index(tmp_path)
    library = search.Library.open(tmp_path, MODEL, lambda text: [1.0, 0.0, 0.0])
    hits = library.retrieve("glioma enhancement", k=2, topics=["glioma"])
    assert [h["id"] for h in hits] == ["chunk_0001", "chunk_0004"]  # two per paper at most
