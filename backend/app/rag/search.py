"""Search the reference library: keyword (BM25) and meaning (vector) search, merged (PR #19, D161).

1. BM25 keyword search over the chunk texts: good for exact terms ("Knosp", "dural tail").
2. Vector search over the chunk embeddings: good for meaning ("what does it look like").
3. The two rankings are merged with Reciprocal Rank Fusion and the best k kept, at most two chunks
   per paper, so one paper cannot fill every slot.

The search for a report (search_card) is the v2 search the strict retrieval test chose (D161): one
richer query per tumor type, from the tumor's own topic plus WHO 2021, reporting and general
papers, and no anatomy topic. An uncertain result gets the same search: the look-alike slot was
dropped, because the passage it returned was rated useless. The query is built from the tumor type
alone. It never holds the tumor's side or regions (assert_no_location checks every query), so the
passages cannot steer a report towards a place. A no-tumor report has no background, so nothing is
searched for it.

The index is two files that ml/rag/build_index.py writes into one folder (D165): chunks.jsonl (the
chunk texts and their paper, page and topic) and vectors.npz (one embedding per chunk, the name of
the embedding model, and the fingerprint of chunks.jsonl). Vectors are ranked by exact cosine
similarity in numpy; there is no ChromaDB. A vectors file made with another embedding model, or for
another chunk file, is refused. Both files hold paper text: git-ignored, never committed.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from app.inference.contract import Hemisphere, Region

CHUNKS_FILE = "chunks.jsonl"
VECTORS_FILE = "vectors.npz"
VECTORS_FORMAT = 1
K = 4  # passages per report
CANDIDATES = 20  # how many results each search method contributes before merging
RRF_K = 60  # the usual Reciprocal Rank Fusion constant
MAX_PER_PAPER = 2
QUERY_PREFIX = "search_query: "  # nomic-embed-text wants a task prefix on every text

_STOP_WORDS = """a an and are as at be by for from has have in is it its of on or that the this
to was were with which what how does do can into than then their there these those also may
more most such not"""
STOP = frozenset(_STOP_WORDS.split())

# v2 (D161): what was rated. Words such as "sellar" or "white matter" describe the tumor type and
# are the same for every card of that type; they never come from the card's regions.
TYPE_QUERY = {
    "glioma": "glioma typical MRI appearance enhancement necrosis edema infiltrative white matter",
    "meningioma": (
        "meningioma typical MRI appearance extra-axial dural-based homogeneous enhancement "
        "dural tail"
    ),
    "pituitary": (
        "pituitary adenoma typical MRI appearance sellar mass suprasellar extension enhancement"
    ),
}
TYPE_TOPIC = {"glioma": "glioma", "meningioma": "meningioma", "pituitary": "pituitary"}
SHARED_TOPICS = ("who2021", "reporting", "general")

_SIDES = tuple(h.value for h in Hemisphere if h is not Hemisphere.CANNOT_VERIFY)
_PLACE = re.compile(
    r"\b(?:" + "|".join(re.escape(w) for w in (*_SIDES, *(r.value for r in Region))) + r")\b",
    re.IGNORECASE,
)

Chunk = dict[str, Any]
Embed = Callable[[str], list[float]]


class LocationInQueryError(ValueError):
    """A search query named a side or a region."""


def assert_no_location(query: str) -> None:
    """Never add the tumor's side or region to a search query (D161)."""
    found = _PLACE.search(query)
    if found:
        raise LocationInQueryError(f"search query names a place: {found.group(0)!r}")


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())
    return [w for w in words if w not in STOP and len(w) > 1]


def rrf_merge(rankings: Iterable[Sequence[str]], k: int = RRF_K) -> list[tuple[str, float]]:
    """rankings: lists of ids, best first. Returns (id, score) pairs, best first."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


class VectorIndex(Protocol):
    def rank(self, embedding: list[float], topics: frozenset[str] | None, n: int) -> list[str]:
        """Ids of the n nearest chunks, nearest first, only from the given topics if any."""
        ...


class IndexMismatchError(ValueError):
    """The vectors file does not belong to this chunk file or this embedding model, or is damaged.
    Rebuild the index with ml/rag/build_index.py."""


def file_fingerprint(path: Path) -> str:
    """sha256 of the file's bytes, in hex."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_vectors(
    path: Path,
    ids: Sequence[str],
    vectors: Sequence[Sequence[float]],
    embed_model: str,
    chunks_file: Path,
) -> None:
    """Write the vectors file for chunks_file (used by ml/rag/build_index.py)."""
    array = np.asarray(vectors, dtype=np.float32)
    if array.ndim != 2 or array.shape[0] != len(ids) or array.shape[1] == 0:
        raise ValueError("one vector per chunk id is needed")
    meta = {
        "format": VECTORS_FORMAT,
        "embed_model": embed_model,
        "chunks_sha256": file_fingerprint(chunks_file),
        "dim": int(array.shape[1]),
    }
    with open(path, "wb") as f:
        np.savez(
            f,
            ids=np.asarray(list(ids), dtype=str),
            vectors=array,
            meta=np.asarray(json.dumps(meta)),
        )


class VectorFile:
    """The chunk embeddings of vectors.npz, checked against the chunk file and the model."""

    def __init__(self, path: Path, chunks: Sequence[Chunk], chunks_file: Path, embed_model: str):
        try:
            # allow_pickle=False: the file holds plain arrays only, never Python objects.
            with np.load(path, allow_pickle=False) as data:
                ids = [str(i) for i in data["ids"]]
                vectors = np.asarray(data["vectors"], dtype=np.float64)
                meta = json.loads(str(data["meta"]))
        except FileNotFoundError:
            raise
        except (OSError, ValueError, KeyError) as exc:
            raise IndexMismatchError(f"{path.name} cannot be read ({type(exc).__name__})") from exc
        if not isinstance(meta, dict) or meta.get("format") != VECTORS_FORMAT:
            raise IndexMismatchError(f"{path.name} has an unknown format")
        if meta.get("embed_model") != embed_model:
            raise IndexMismatchError(
                f"{path.name} was made with embedding model {meta.get('embed_model')!r}, "
                f"not {embed_model!r}"
            )
        if meta.get("chunks_sha256") != file_fingerprint(chunks_file):
            raise IndexMismatchError(f"{path.name} was made for another {chunks_file.name}")
        if ids != [c["id"] for c in chunks]:
            raise IndexMismatchError(f"{path.name} lists other chunk ids than {chunks_file.name}")
        if vectors.ndim != 2 or vectors.shape != (len(ids), meta.get("dim")):
            raise IndexMismatchError(f"{path.name} has vectors of the wrong shape")
        norms = np.linalg.norm(vectors, axis=1)
        if not np.all(np.isfinite(vectors)) or np.any(norms == 0):
            raise IndexMismatchError(f"{path.name} has empty or invalid vectors")
        self._ids = ids
        self._unit = vectors / norms[:, None]
        self._topics = [str(c["topic"]) for c in chunks]

    @property
    def dim(self) -> int:
        return int(self._unit.shape[1])

    def rank(self, embedding: list[float], topics: frozenset[str] | None, n: int) -> list[str]:
        query = np.asarray(embedding, dtype=np.float64)
        if query.shape != (self.dim,):
            raise IndexMismatchError("the query embedding has another length than the index")
        norm = float(np.linalg.norm(query))
        if not np.isfinite(norm) or norm == 0:
            return []
        scores = self._unit @ (query / norm)
        out: list[str] = []
        for i in np.argsort(-scores, kind="stable"):
            if topics and self._topics[i] not in topics:
                continue
            out.append(self._ids[i])
            if len(out) >= n:
                break
        return out


def read_chunks(chunks_file: Path) -> list[Chunk]:
    with open(chunks_file, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


class Library:
    """The chunks with their keyword index, a vector index and the function that embeds a query."""

    def __init__(self, chunks: list[Chunk], vectors: VectorIndex, embed: Embed) -> None:
        from rank_bm25 import BM25Okapi

        self.chunks = chunks
        self.by_id = {c["id"]: c for c in chunks}
        self._bm25 = BM25Okapi([tokenize(c["text"]) for c in chunks])
        self._vectors = vectors
        self._embed = embed

    @classmethod
    def open(cls, index_dir: Path, embed_model: str, embed: Embed) -> Library:
        """The index ml/rag/build_index.py wrote into index_dir; refused if it does not match."""
        chunks_file, vectors_file = index_dir / CHUNKS_FILE, index_dir / VECTORS_FILE
        for needed in (chunks_file, vectors_file):
            if not needed.exists():
                raise FileNotFoundError(f"{needed} not found: build the index first")
        chunks = read_chunks(chunks_file)
        return cls(chunks, VectorFile(vectors_file, chunks, chunks_file, embed_model), embed)

    def bm25_ranking(
        self, query: str, topics: frozenset[str] | None, n: int = CANDIDATES
    ) -> list[str]:
        scores = self._bm25.get_scores(tokenize(query))
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        out: list[str] = []
        for i in order:
            if scores[i] <= 0:
                break
            chunk = self.chunks[i]
            if topics and chunk["topic"] not in topics:
                continue
            out.append(chunk["id"])
            if len(out) >= n:
                break
        return out

    def vector_ranking(
        self, query: str, topics: frozenset[str] | None, n: int = CANDIDATES
    ) -> list[str]:
        return self._vectors.rank(self._embed(QUERY_PREFIX + query), topics, n)

    def retrieve(
        self,
        query: str,
        k: int = K,
        topics: Iterable[str] | None = None,
        max_per_paper: int = MAX_PER_PAPER,
    ) -> list[Chunk]:
        wanted = frozenset(topics) if topics else None
        merged = rrf_merge([self.bm25_ranking(query, wanted), self.vector_ranking(query, wanted)])
        hits: list[Chunk] = []
        per_paper: dict[str, int] = {}
        for cid, score in merged:
            chunk = dict(self.by_id[cid])
            if per_paper.get(chunk["file"], 0) >= max_per_paper:
                continue
            per_paper[chunk["file"]] = per_paper.get(chunk["file"], 0) + 1
            chunk["score"] = round(score, 4)
            hits.append(chunk)
            if len(hits) >= k:
                break
        return hits


def card_query(card: Mapping[str, Any]) -> tuple[str, list[str]] | None:
    """The query and topics for a facts card; None when there is no tumor (no background)."""
    tumor_type = card.get("tumor_type") or {}
    label = tumor_type.get("label")
    if not card.get("tumor_present") or label not in TYPE_QUERY:
        return None
    query = TYPE_QUERY[label]
    assert_no_location(query)
    return query, [TYPE_TOPIC[label], *SHARED_TOPICS]


def search_card(library: Library, card: Mapping[str, Any], k: int = K) -> list[Chunk]:
    found = card_query(card)
    if found is None:
        return []
    query, topics = found
    return library.retrieve(query, k=k, topics=topics)
