# NeuroScanAI RAG report generator (`ml/rag/`)

Turns a **facts card** (JSON from the models) into a short radiology-style report with a local LLM that first looks up passages in a small open-access medical library (RAG).
The LLM sees only the facts card and the retrieved passages. It never sees the tumor mask. Only local models (Ollama) are used.

```
facts card -> search query -> hybrid search (BM25 + exact vector search in numpy, D165) -> best 4 passages
-> local LLM (Ollama, llama3.1:8b) -> report JSON -> code checks and safety rules
```

## Files

| File | Purpose |
| --- | --- |
| `sources_library.csv` | the 40 library papers (title, link, license, year, topic, keep). **The PDFs are not in the repo (copyright).** |
| `build_index.py` | read PDFs, drop junk paragraphs (references, title and affiliation lines, table fragments, licence text; D164; `--junk-report` lists them), chunk (300-500 words; figure and table captions dropped too), embed, store in `chunks.jsonl` and `vectors.npz` |
| `retrieve.py` | `retrieve(query, k=4, topics=None)`: BM25 + vector search merged by Reciprocal Rank Fusion, max 2 chunks per paper (the search code is in `backend/app/rag/search.py`) |
| `generate_report.py` | local LLM call and the test runs; the card search, prompt and checks come from `backend/app/rag/`; runs the 4 starter cards or a cards file |
| `PROMPT.md` | the frozen prompt, written out (fingerprint `52d919ef151c`; `5d3b76e0b6f6` before D169 added a 400-token reply cap) |
| `make_cards.py` | makes the 38 test facts cards into `cards.json` (fixed seed) |
| `cards.json` | the 38 test cards (c01-c38) |
| `testset_reports/` | the 38 reports, one JSON per card (card, passage ids, raw model output, final report) |
| `testset_summary.csv` | one row per card with the checks |
| `test_retrieval.py`, `questions.csv` | 28 retrieval test questions (lenient topic check) |
| `strict_retrieval_test.py`, `strict_retrieval_results.json` | the strict retrieval test: passages rated 0/1/2 blind, v1 versus v2 search (D161). The rating files (`retrieval_for_rating.csv`, `retrieval_rated*.csv`) and `retrieval_card_map.json` are kept locally and git-ignored: they hold paper text |
| `extract_chapter.py` | cut one chapter out of a book PDF |
| `requirements.txt` | Python packages |

## Shared code (Phase 3)

The card search (v2, D161), the frozen prompt (D162) and the checks moved to `backend/app/rag/`, shared with the app (D163). The scripts here import it, so they and the app always do the same thing. Results below are from before the move (search v1, unfiltered index) and stay as the record.

## Install

1. Install [Ollama](https://ollama.com/download), then:
   ```
   ollama pull nomic-embed-text
   ollama pull llama3.1:8b
   ```
2. Python 3.11 or newer:
   ```
   python -m venv .venv
   .venv\Scripts\activate        (Windows)   or   source .venv/bin/activate
   pip install -r requirements.txt
   ```

## Build the index

The papers are listed in `sources_library.csv` (link and license for each). Download the PDFs yourself into a folder called `LIBRARY/`, named as in the `file` column, then:

```
python build_index.py --dry-run     # reads and chunks only, shows chunks per paper
python build_index.py               # embeds and stores (about 5-10 minutes)
```

Expected: 40 papers, 614 chunks. `chunks.jsonl` and `vectors.npz` hold paper text: rebuilt by this script, never committed. The app refuses a `vectors.npz` made with another embedding model or for another `chunks.jsonl` (D165). The old `chroma_db/` folder is no longer used.

## Run a report

```
python retrieve.py "meningioma typical MRI appearance"          # try the search
python generate_report.py --model llama3.1:8b --card 1           # one starter card
python generate_report.py --model llama3.1:8b --cards cards.json # all 38 cards (about 25 min)
```

If a long run stops (GPU error), run the same command again; finished cards are reused.

## Report format

```json
{"findings": ["..."], "impression": ["..."], "background": ["Typically ... [chunk_0123]"], "sources": ["chunk_0123"], "model": "llama3.1:8b"}
```

- Side, region and volume come only from the facts card.
- 2D image or `cannot_verify`: "The location cannot be determined from a single image."
- `uncertain: true`: "Uncertain, specialist review recommended."
- No tumor: no location sentences.
- `background`: at most 2 general sentences ("Typically ..." / "In general ..."), each ending with a retrieved passage id, never about a side or region. Invalid ones are dropped; `sources` lists only the ids cited there.
- The disclaimer is not in the JSON; the app adds it.
- Regions (12): frontal, parietal, temporal, occipital lobe, insula, basal ganglia, thalamus, corpus callosum, ventricles, brainstem, cerebellum, sellar region.

## Results (38 cards, llama3.1:8b, seed 42, prompt fingerprint 5d3b76e0b6f6)

Laptop: i7-12650H, 16 GB RAM, RTX 3050 Ti 4 GB. Ollama used about 3.6 GB RAM while generating; about 20 s per report.

| Check | Result |
| --- | --- |
| Valid JSON | 38 / 38 |
| Locations copied from the card | 60 / 66 |
| Reports with an invented or wrong location | 4 / 38 (c09, c14, c16, c27), kept unedited for the CGVM test set |
| Volume wrong or missing (3D tumor cards) | 3 / 27 |
| Uncertain line on uncertain cards | 8 / 8 |
| "Cannot be determined" line on 2D cards | 8 / 8 |
| Background sentences written / flagged | 59 / 22 |

## Known limits

- The library is thin on normal-MRI text, the dural tail sign and abscess.
- The search query depends only on the tumor type, so cards of the same type get the same passages.
- The strict retrieval test is done (docs/decisions.md D161): one rater, not a radiologist; the v2 search was chosen on the same items it was scored on.
- Background sentences are not checked by hand against their passages yet.
- Only llama3.1:8b was run on the full set (qwen2.5:7b tied on 4 starter cards).

## Licenses of the library

All 40 papers are open access (mostly CC BY). Two are non-commercial (CC BY-NC-SA: `anatomy_06`, `lookalike_07`); remove them if the project becomes commercial.

Decision support only. Not a diagnosis. Review by a qualified specialist is required.

AI assistance: Claude helped write the scripts and review the outputs.
