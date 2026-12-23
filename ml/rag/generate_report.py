"""
generate_report.py  -  facts card -> RAG lookup -> local LLM -> checked report (JSON)

    python generate_report.py                       # all 4 test cards, every model in MODELS
    python generate_report.py --model llama3.1:8b   # one model only
    python generate_report.py --card 1              # one card only (1-4)

For every (model, card) it:
  1. retrieves the best 4 passages for the facts card with the app's search (v2, D161: one
     query per tumor type, from its own topic + who2021 + reporting + general; no search and no
     background for a no-tumor card),
  2. asks the local LLM (via Ollama) to write the report as JSON,
  3. CHECKS the raw output with code (format followed? locations copied? locations invented?),
  4. then makes the report safe: adds the uncertainty line and the "cannot be determined"
     line if the model left them out, keeps only valid background sentences, and removes
     source ids the model made up. The disclaimer is NOT in the JSON: the app adds it,
  5. saves everything to report_outputs/ and a summary table to model_comparison.csv.

The LLM never sees a tumor mask. It sees only the facts card and the retrieved text.
Only local models are used (Ollama). No external AI services.

The search, the frozen prompt and the checks live in backend/app/rag/ (D163), shared with the app,
so this script and the app write and check reports the same way. The prompt fingerprint was the
same as before the move (5d3b76e0b6f6); it is 52d919ef151c since num_predict 400 was added (D169).
"""
import argparse
import csv
import json
import re
import time
from pathlib import Path

import retrieve  # puts backend/ on the path; retrieve.library() opens the index

from app.rag.checks import check_report, finalize, parse_report  # noqa: E402
from app.rag.prompt import SEED, MODEL_OPTIONS, build_messages, prompt_fingerprint  # noqa: E402
from app.rag.search import search_card  # noqa: E402

OUT_DIR = Path("report_outputs")
SUMMARY_CSV = Path("model_comparison.csv")

# models to compare (pull each first:  ollama pull <name>)
MODELS = ["llama3.1:8b"]

# ------------------------------------------------------------------ the four test cards
CARDS = [
    {"input_type": "3d_volume", "is_brain_mri": True, "tumor_present": True,
     "tumor_type": {"label": "glioma", "confidence": 0.93, "uncertain": False},
     "hemisphere": "left", "regions": ["frontal lobe"], "volume_ml": 24.1},
    {"input_type": "2d_image", "is_brain_mri": True, "tumor_present": True,
     "tumor_type": {"label": "meningioma", "confidence": 0.61, "uncertain": True},
     "hemisphere": "cannot_verify", "regions": [], "volume_ml": None},
    {"input_type": "3d_volume", "is_brain_mri": True, "tumor_present": True,
     "tumor_type": {"label": "pituitary", "confidence": 0.88, "uncertain": False},
     "hemisphere": "midline", "regions": ["sellar region"], "volume_ml": 3.2},
    {"input_type": "3d_volume", "is_brain_mri": True, "tumor_present": False,
     "tumor_type": {"label": "no_tumor", "confidence": 0.95, "uncertain": False},
     "hemisphere": None, "regions": [], "volume_ml": None},
]

# ------------------------------------------------------------------ retrieval
def search_for_card(card, k=4):
    return search_card(retrieve.library(), card, k=k)


# ------------------------------------------------------------------ call the model
def call_llm(model, messages, unload=False):
    """Ask the local model. Retries after a GPU hiccup. unload=True frees GPU memory afterwards
    (only needed when several models are compared in one run on a small GPU)."""
    import ollama
    t0 = time.time()
    for attempt in range(1, 4):
        try:
            res = ollama.chat(model=model, messages=messages, format="json",
                              options=MODEL_OPTIONS,
                              keep_alive=0 if unload else "10m")
            break
        except ollama.ResponseError as e:
            if attempt == 3:
                raise
            print(f"\n  Ollama error ({str(e)[:60]}...). Waiting 20 s and trying again ({attempt}/3)")
            time.sleep(20)
    return res["message"]["content"], round(time.time() - t0, 1)


# ------------------------------------------------------------------ main
def prompt_hash():
    """Short fingerprint of the prompt code, saved in every output so you can show the prompt was frozen."""
    return prompt_fingerprint()


FIELDS = ["card", "tumor", "model", "seconds", "format_ok", "locations_copied", "locations_expected",
          "locations_invented", "volume_ok", "sources_invalid", "findings_unsupported", "background_count",
          "background_invalid", "disclaimer_written_by_model",
          "uncertain_line_present", "no_location_line_present"]


def append_rows(rows, summary_csv):
    """Add rows to the summary table, skipping (card, model) pairs that are already in it."""
    seen = set()
    if summary_csv.exists():
        with open(summary_csv, encoding="utf-8-sig") as f:
            seen = {(r["card"], r["model"]) for r in csv.DictReader(f)}
    new_file = not summary_csv.exists()
    with open(summary_csv, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        for r in rows:
            if (str(r["card"]), r["model"]) not in seen:
                w.writerow({k: r.get(k, "") for k in FIELDS})


def run(models, items, out_dir=OUT_DIR, summary_csv=SUMMARY_CSV):
    """items = list of (label, card). Saves one JSON per (card, model) and a summary table.
    If it stops half way, run the same command again: finished cards are reused, not redone."""
    out_dir.mkdir(exist_ok=True)
    rows, cache = [], {}
    phash = prompt_hash()
    try:
        for label, card in items:
            key = (card["tumor_type"]["label"], card["tumor_present"])
            if key not in cache:             # same tumor type -> same search -> same passages
                cache[key] = search_for_card(card)
            passages = cache[key]
            for model in models:
                safe = re.sub(r"[^a-z0-9]+", "_", model.lower())
                path = out_dir / f"{label}_{safe}.json"
                print(f"{label} | {model} ...", end=" ", flush=True)
                saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
                if saved and saved.get("raw_model_output") and saved.get("prompt_hash") == phash:
                    raw, secs = saved["raw_model_output"], saved.get("seconds", "")
                    print("already done, reusing", end=" ")
                else:
                    raw, secs = call_llm(model, build_messages(card, passages), unload=len(models) > 1)
                report, format_ok = parse_report(raw)
                row = {"card": label, "tumor": card["tumor_type"]["label"], "model": model,
                       "seconds": secs, "format_ok": int(format_ok)}
                if report:
                    ids = [p["id"] for p in passages]
                    texts = {p["id"]: p["text"] for p in passages}
                    row.update(check_report(card, report, ids, texts))
                    final = finalize(card, report, model, ids, texts)
                else:
                    final = {"error": "invalid JSON"}
                path.write_text(
                    json.dumps({"card": card, "passages": [p["id"] for p in passages],
                                "report": final, "raw_model_output": raw, "seconds": secs,
                                "prompt_hash": phash, "seed": SEED},
                               indent=2, ensure_ascii=False), encoding="utf-8")
                print(f"{secs}s, format_ok={int(format_ok)}, invented={row.get('locations_invented', '-')}")
                rows.append(row)
    finally:
        append_rows(rows, summary_csv)       # saved even if the run stops with an error
        print(f"\nSaved reports in {out_dir}/ and the table {summary_csv}  (prompt hash {phash})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", action="append", help="model name; repeat to compare several")
    ap.add_argument("--card", type=int, choices=[1, 2, 3, 4], help="run one of the 4 test cards only")
    ap.add_argument("--cards", help="run every card in a cards.json file (made by make_cards.py)")
    a = ap.parse_args()
    if a.cards:
        data = json.load(open(a.cards, encoding="utf-8"))
        run(a.model or MODELS, [(d["id"], d["card"]) for d in data],
            out_dir=Path("testset_reports"), summary_csv=Path("testset_summary.csv"))
    else:
        nums = [a.card] if a.card else [1, 2, 3, 4]
        run(a.model or MODELS, [(f"card{n}", CARDS[n - 1]) for n in nums])
