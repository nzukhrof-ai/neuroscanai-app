"""
build_index.py  -  NeuroScanAI RAG library builder (steps: read PDFs -> chunk -> embed -> store)

Run from the folder that contains `library/` and `sources_library.csv`:
    python build_index.py            # builds everything
    python build_index.py --dry-run  # only reads and chunks (no Ollama needed), prints a summary
    python build_index.py --junk-report  # like --dry-run, and lists what the junk filter drops

What it does
  1. Reads sources_library.csv and keeps rows whose `keep` is yes or maybe.
  2. Reads each PDF in library/, drops the reference list, cleans the text, and drops junk paragraphs
     (reference entries, title and affiliation lines, table fragments, licence and declaration text; D164).
  3. Cuts the text into chunks of about 300-500 words (with a small overlap).
  4. Embeds each chunk with a local Ollama embedding model.
  5. Stores chunks + metadata in ChromaDB (folder chroma_db/) and in chunks.jsonl
     (chunks.jsonl is used later for BM25 keyword search).

Chunk ids look like chunk_0001 so the report's "sources" field can point to them.
Do NOT commit chroma_db/ or chunks.jsonl to Git. They are rebuilt by this script.
"""
import argparse
import json
import re
import unicodedata
import sys
from pathlib import Path

import pandas as pd
import pymupdf  # PyMuPDF

# ------------------------------------------------------------------ settings
LIBRARY_DIR = Path("library")
SOURCES_CSV = Path("sources_library.csv")
CHROMA_DIR = Path("chroma_db")
CHUNKS_JSONL = Path("chunks.jsonl")
COLLECTION = "library"

EMBED_MODEL = "nomic-embed-text"   # run: ollama pull nomic-embed-text
KEEP_VALUES = {"yes", "maybe"}     # rows marked "no" are skipped

TARGET_WORDS = 400    # aim for chunks of about this size
MAX_WORDS = 500       # never go above this
MIN_WORDS = 120       # merge anything smaller into its neighbour
OVERLAP_WORDS = 50    # words repeated between neighbouring chunks
EMBED_BATCH = 16

REF_HEADING = re.compile(r"^\s*(references|reference list|bibliography|literature cited)\s*$", re.I)


# ------------------------------------------------------------------ reading
def read_pdf_blocks(path: Path):
    """Return a list of (page_number, paragraph_text) for one PDF."""
    out = []
    with pymupdf.open(path) as doc:
        for page_no, page in enumerate(doc, start=1):
            blocks = page.get_text("blocks", sort=True)  # (x0, y0, x1, y1, text, no, type)
            for b in blocks:
                if b[6] != 0:  # 0 = text, 1 = image
                    continue
                text = clean(b[4])
                if text:
                    out.append((page_no, text))
    return out


def clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)        # turns ligatures (fi, fl, ff) into normal letters
    text = text.replace("\u00ad", "")                 # soft hyphen
    text = re.sub(r"-\n(?=[a-z])", "", text)          # join words split across lines
    text = re.sub(r"\s*\n\s*", " ", text)             # line breaks inside a paragraph -> space
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()


def drop_references(blocks):
    """Cut the paragraph list at the last 'References' heading in the second half."""
    cut = None
    for i, (_, text) in enumerate(blocks):
        if REF_HEADING.match(text) and i > len(blocks) * 0.4:
            cut = i
    return blocks[:cut] if cut is not None else blocks


def looks_like_noise(text: str) -> bool:
    """Page headers, 'Downloaded from', very short lines, mostly digits."""
    if len(text.split()) < 4:
        return True
    letters = sum(c.isalpha() for c in text)
    return letters < 0.5 * len(text)


# Junk paragraphs (D164). The strict retrieval test found that 50 of 112 question passages were useless: title pages,
# author and affiliation lists, reference lists, table fragments, licence text. Measured per paragraph block, before
# chunking, so useful text next to junk in the same chunk is kept. Counts are per 100 words of the block. A long
# block (60+ words) may mix useful text with junk, so it needs stronger evidence.
JUNK_REF = re.compile(r"\bet al\b|\bdoi\b|https?://|\b\d+\s*\(\d+\)\s*:\s*[\dE]+|\b(?:19|20)\d{2}\s*[;:]\s*\d+"
                      r"|\((?:19|20)\d{2}[a-z]?\)|\bPMID\b|Google Scholar|CrossRef", re.I)
JUNK_REF_START = re.compile(r"^\s*(?:\[?\d{1,3}[\].]\s*)?[A-Z][A-Za-z'\-]+,?\s+(?:[A-Z]{1,3}[,.]|[A-Z]\.\s?[A-Z]?\.?,)")
JUNK_AFFILIATION = re.compile(r"\bUniversit\w*|\bDepartment\b|\bHospital\b|\bInstitute\b|\bSchool of\b|\bFaculty\b"
                              r"|\bCent(?:er|re) for\b|@|\bCorrespondence\b|\bCorresponding author\b|\bORCID\b"
                              r"|\bReceived\b|\bAccepted\b|\bRevised\b|\bPublished\b|\bAcademic Editor\b|\bCitation:"
                              r"|\bE-?mail\b", re.I)
JUNK_LICENCE = re.compile(r"Creative Commons|\blicen[cs]\w*|open access article|unrestricted use|\u00a9|\bcopyright\b"
                          r"|conflicts? of interest|competing interests?|\bfunding\b|\bgrant\b|author contributions"
                          r"|data availability|ethics (?:approval|statement|committee)|informed consent|acknowledg\w*"
                          r"|publisher'?s note|supplementary (?:information|material)|\bsponsor\w*", re.I)
JUNK_NUMERIC_TOKEN = re.compile(r"[\d.,%\u00b1+\-\u2013/()<>=:;x]+|[A-Za-z]|\+{1,3}|-")
JUNK_LONG_BLOCK = 60
# Figure and table captions (owner's decision, 2026-12-23): most describe one patient and name a side or a lobe
# ("a left parietal region" caption entered the v2 top 4). A block that starts with the label and number followed by
# caption punctuation, a capital letter or a panel letter is a caption ("Figure 3.", "Fig. 5 Patient", "TABLE 1. Level",
# "Fig. 4 a Sagittal", "Figures 1A-B. Five-year-old"); body text that starts with a reference and a lowercase verb
# ("Table 2 shows ...") is kept.
JUNK_CAPTION = re.compile(r"^\s*(?i:(?:supplementary\s+)?(?:fig(?:ure)?s?\.?|table))\s*S?\d+[A-Za-z]?"
                          r"(?:[\u2013-][A-Za-z])?(?:\s*[.:|]|\s+[\u2013\u2014-]|\s+[A-Z(]|\s+[a-z]\s+[A-Z])")


def junk_kind(text: str, page: int):
    """The kind of junk this paragraph block is, or None for normal text."""
    n = max(1, len(text.split()))
    long_block = n >= JUNK_LONG_BLOCK
    ref = 100 * len(JUNK_REF.findall(text)) / n
    affiliation = 100 * len(JUNK_AFFILIATION.findall(text)) / n
    licence = 100 * len(JUNK_LICENCE.findall(text)) / n
    tokens = text.split()
    numeric = sum(bool(JUNK_NUMERIC_TOKEN.fullmatch(t)) for t in tokens) / max(1, len(tokens))
    starts_like_ref = bool(JUNK_REF_START.match(text)) or text.lower().startswith(("references", "bibliography"))
    if ref >= 8 or (not long_block and ref >= 5) or (starts_like_ref and ref >= (4 if long_block else 2.5)):
        return "reference"
    if affiliation >= 4.5 or (page <= 2 and not long_block and affiliation >= 2.5):
        return "title/affiliation"
    if licence >= 4:
        return "licence/declaration"
    if numeric >= 0.40 or (not long_block and numeric >= 0.30):
        return "table"
    if JUNK_CAPTION.match(text):
        return "caption"
    return None


def drop_junk(blocks):
    """Returns (kept blocks, dropped [(page, kind, text)])."""
    kept, dropped = [], []
    for page, text in blocks:
        kind = None if looks_like_noise(text) else junk_kind(text, page)
        if kind:
            dropped.append((page, kind, text))
        else:
            kept.append((page, text))
    return kept, dropped


# ------------------------------------------------------------------ chunking
def split_long(text: str):
    """Split one very long paragraph into sentences-groups under MAX_WORDS."""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    parts, cur, n = [], [], 0
    for s in sentences:
        w = len(s.split())
        if cur and n + w > TARGET_WORDS:
            parts.append(" ".join(cur))
            cur, n = [], 0
        cur.append(s)
        n += w
    if cur:
        parts.append(" ".join(cur))
    return parts


def make_chunks(blocks):
    """blocks -> list of dicts {text, page_start}. Respects paragraph boundaries."""
    units = []
    for page, text in blocks:
        if looks_like_noise(text):
            continue
        if len(text.split()) > MAX_WORDS:
            units.extend((page, p) for p in split_long(text))
        else:
            units.append((page, text))

    chunks, cur, n, page0 = [], [], 0, None
    for page, text in units:
        w = len(text.split())
        if cur and (n + w > MAX_WORDS or n >= TARGET_WORDS):
            chunks.append({"text": " ".join(cur), "page_start": page0})
            tail = " ".join(" ".join(cur).split()[-OVERLAP_WORDS:])  # overlap
            cur, n, page0 = [tail], len(tail.split()), page
        if page0 is None:
            page0 = page
        cur.append(text)
        n += w
    if cur:
        chunks.append({"text": " ".join(cur), "page_start": page0})

    # merge a too-small last chunk into the previous one
    if len(chunks) > 1 and len(chunks[-1]["text"].split()) < MIN_WORDS:
        chunks[-2]["text"] += " " + chunks[-1]["text"]
        chunks.pop()
    return chunks


# ------------------------------------------------------------------ main
def load_sources():
    df = pd.read_csv(SOURCES_CSV)
    df["keep"] = df["keep"].astype(str).str.strip().str.lower()
    df = df[df["keep"].isin(KEEP_VALUES)].copy()
    return df


def find_pdf(name: str):
    """Match the file name ignoring upper/lower case (Meningioma_01.pdf vs meningioma_01.pdf)."""
    target = name.strip().lower()
    for p in LIBRARY_DIR.glob("*.pdf"):
        if p.name.lower() == target:
            return p
    return None


def embed_texts(texts):
    import ollama
    vecs = []
    for i in range(0, len(texts), EMBED_BATCH):
        batch = ["search_document: " + t for t in texts[i:i + EMBED_BATCH]]
        res = ollama.embed(model=EMBED_MODEL, input=batch)
        vecs.extend(res["embeddings"])
        print(f"  embedded {min(i + EMBED_BATCH, len(texts))}/{len(texts)}", end="\r")
    print()
    return vecs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="read + chunk only, no embeddings")
    ap.add_argument("--junk-report", action="store_true", help="like --dry-run, and list what the junk filter drops")
    args = ap.parse_args()
    if args.junk_report:
        args.dry_run = True

    if not SOURCES_CSV.exists():
        sys.exit(f"Cannot find {SOURCES_CSV}. Put it next to this script.")
    if not LIBRARY_DIR.exists():
        sys.exit(f"Cannot find the folder {LIBRARY_DIR}/ with your PDFs.")

    sources = load_sources()
    print(f"{len(sources)} papers marked yes/maybe in {SOURCES_CSV}")

    records, missing, junk = [], [], []
    for _, row in sources.iterrows():
        pdf = find_pdf(row["file"])
        if pdf is None:
            missing.append(row["file"])
            continue
        blocks, dropped = drop_junk(drop_references(read_pdf_blocks(pdf)))
        junk.extend((pdf.name, page, kind, text) for page, kind, text in dropped)
        chunks = make_chunks(blocks)
        for c in chunks:
            records.append({
                "text": c["text"],
                "file": pdf.name,
                "title": str(row["title"]),
                "topic": str(row["topic"]),
                "year": str(row["year"]),
                "license": str(row["license"]),
                "page": int(c["page_start"] or 1),
            })
        words = sum(len(c["text"].split()) for c in chunks)
        print(f"{pdf.name:24s} {len(chunks):3d} chunks  {words:6d} words  {len(dropped):4d} junk blocks dropped")

    if missing:
        print("\nPDF NOT FOUND in library/ (check the file names):")
        for m in missing:
            print("  -", m)
    if not records:
        sys.exit("No chunks were made.")

    for i, r in enumerate(records, start=1):
        r["id"] = f"chunk_{i:04d}"

    sizes = [len(r["text"].split()) for r in records]
    print(f"\nTotal: {len(records)} chunks | words per chunk: "
          f"min {min(sizes)}, average {sum(sizes)//len(sizes)}, max {max(sizes)}")

    kinds = {}
    for _, _, kind, _ in junk:
        kinds[kind] = kinds.get(kind, 0) + 1
    print(f"Junk blocks dropped: {len(junk)} ({', '.join(f'{k} {v}' for k, v in sorted(kinds.items()))}), "
          f"{sum(len(t.split()) for *_, t in junk)} words")
    if args.junk_report:
        for kind in sorted(kinds):
            print(f"\n== {kind}: first 5")
            for name, page, _, text in [j for j in junk if j[2] == kind][:5]:
                print(f"  {name} p{page}: {text[:160]}")

    if args.dry_run:
        print("Dry run finished. Nothing was embedded or saved.")
        return

    # keep a plain copy of every chunk for BM25 keyword search later
    with open(CHUNKS_JSONL, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    import chromadb
    print(f"\nEmbedding with {EMBED_MODEL} ...")
    vectors = embed_texts([r["text"] for r in records])

    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    try:
        client.delete_collection(COLLECTION)  # rebuild from scratch every time
    except Exception:
        pass
    col = client.create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})
    for i in range(0, len(records), 100):
        part = records[i:i + 100]
        col.add(
            ids=[r["id"] for r in part],
            documents=[r["text"] for r in part],
            embeddings=vectors[i:i + 100],
            metadatas=[{k: r[k] for k in ("file", "title", "topic", "year", "license", "page")} for r in part],
        )
    print(f"Done. {col.count()} chunks stored in {CHROMA_DIR}/ and {CHUNKS_JSONL}")


if __name__ == "__main__":
    main()
