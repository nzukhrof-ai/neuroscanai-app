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

The search code itself lives in backend/app/rag/search.py, shared with the app (D163), so the
script and the app always search the same way. This file opens the index built by build_index.py
and embeds queries with the local Ollama.
"""
import argparse
import os
import sys
from pathlib import Path

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")  # ChromaDB: send nothing anywhere
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.rag.search import Library  # noqa: E402  (after the path line above)

CHROMA_DIR = Path("chroma_db")
CHUNKS_JSONL = Path("chunks.jsonl")
EMBED_MODEL = "nomic-embed-text"

_state = {}


def embed(text):
    import ollama
    return ollama.embed(model=EMBED_MODEL, input=[text])["embeddings"][0]


def library():
    """Open the index once."""
    if "library" not in _state:
        if not CHUNKS_JSONL.exists():
            raise SystemExit("chunks.jsonl not found. Run build_index.py first.")
        _state["library"] = Library.open(CHROMA_DIR, CHUNKS_JSONL, embed)
    return _state["library"]


def retrieve(query: str, k: int = 4, topics=None, max_per_paper: int = 2):
    return library().retrieve(query, k=k, topics=topics, max_per_paper=max_per_paper)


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
