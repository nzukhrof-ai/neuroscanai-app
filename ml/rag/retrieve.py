"""
retrieve.py  -  search the NeuroScanAI library (hybrid: keyword BM25 + meaning/vector search)

Use from the command line:
    python retrieve.py "meningioma typical MRI appearance"
    python retrieve.py "dural tail sign" --topic meningioma
    python retrieve.py "report wording for a normal brain MRI" --k 6

Use from other code:
    from retrieve import retrieve
    hits = retrieve("pituitary macroadenoma suprasellar extension", k=4)
    # each hit: {"id", "topic", "title", "file", "year", "page", "text", "score"}

How it works
  1. BM25 keyword search over chunks.jsonl  -> good for exact terms ("Knosp", "dural tail")
  2. Vector search in ChromaDB              -> good for meaning ("what does it look like")
  3. The two rankings are merged with Reciprocal Rank Fusion (RRF) and the best k are kept,
     with at most 2 chunks per paper so one paper cannot fill every slot.
A cross-encoder reranker can be added later if the hit rate is low.
"""
import argparse
import json
import re
from pathlib import Path

from rank_bm25 import BM25Okapi

CHROMA_DIR = Path("chroma_db")
CHUNKS_JSONL = Path("chunks.jsonl")
COLLECTION = "library"
EMBED_MODEL = "nomic-embed-text"

CANDIDATES = 20   # how many results each search method contributes before merging
RRF_K = 60        # standard RRF constant

STOP = set("""a an and are as at be by for from has have in is it its of on or that the this to was were
with which what how does do can into than then their there these those also may more most such not""".split())

_state = {}


def tokenize(text: str):
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())
    return [w for w in words if w not in STOP and len(w) > 1]


def _load():
    """Load chunks, BM25 and the Chroma collection once."""
    if _state:
        return _state
    if not CHUNKS_JSONL.exists():
        raise SystemExit("chunks.jsonl not found. Run build_index.py first.")
    chunks = [json.loads(line) for line in open(CHUNKS_JSONL, encoding="utf-8")]
    _state["chunks"] = chunks
    _state["by_id"] = {c["id"]: c for c in chunks}
    _state["bm25"] = BM25Okapi([tokenize(c["text"]) for c in chunks])
    import chromadb
    _state["col"] = chromadb.PersistentClient(path=str(CHROMA_DIR)).get_collection(COLLECTION)
    return _state


def rrf_merge(rankings, k=RRF_K):
    """rankings: list of lists of ids (best first). Returns [(id, score)] best first."""
    scores = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


def bm25_ranking(state, query, topics=None, n=CANDIDATES):
    scores = state["bm25"].get_scores(tokenize(query))
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    out = []
    for i in order:
        if scores[i] <= 0:
            break
        c = state["chunks"][i]
        if topics and c["topic"] not in topics:
            continue
        out.append(c["id"])
        if len(out) >= n:
            break
    return out


def vector_ranking(state, query, topics=None, n=CANDIDATES):
    import ollama
    emb = ollama.embed(model=EMBED_MODEL, input=["search_query: " + query])["embeddings"][0]
    kwargs = {"query_embeddings": [emb], "n_results": n}
    if topics:
        kwargs["where"] = {"topic": {"$in": list(topics)}}
    res = state["col"].query(**kwargs)
    return res["ids"][0]


def retrieve(query: str, k: int = 4, topics=None, max_per_paper: int = 2):
    state = _load()
    topics = set(topics) if topics else None
    merged = rrf_merge([bm25_ranking(state, query, topics), vector_ranking(state, query, topics)])
    hits, per_paper = [], {}
    for cid, score in merged:
        c = dict(state["by_id"][cid])
        # diversity: do not let one paper fill all the slots
        if per_paper.get(c["file"], 0) >= max_per_paper:
            continue
        per_paper[c["file"]] = per_paper.get(c["file"], 0) + 1
        c["score"] = round(score, 4)
        hits.append(c)
        if len(hits) >= k:
            break
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--k", type=int, default=4)
    ap.add_argument("--topic", action="append", help="limit to a topic, e.g. meningioma (can repeat)")
    args = ap.parse_args()
    for i, h in enumerate(retrieve(args.query, args.k, args.topic), start=1):
        print(f"\n#{i}  {h['id']}  [{h['topic']}]  score {h['score']}")
        print(f"    {h['title']} ({h['year']}, page {h['page']})")
        print("    " + h["text"][:350].replace("\n", " ") + " ...")


if __name__ == "__main__":
    main()