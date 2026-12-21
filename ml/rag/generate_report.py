"""
generate_report.py  -  facts card -> RAG lookup -> local LLM -> checked report (JSON)

    python generate_report.py                       # all 4 test cards, every model in MODELS
    python generate_report.py --model llama3.1:8b   # one model only
    python generate_report.py --card 1              # one card only (1-4)

For every (model, card) it:
  1. builds a search query from the facts card and retrieves the best 4 passages
     (only from the tumor's own topic + who2021 + anatomy + reporting; "normal" for no-tumor),
  2. asks the local LLM (via Ollama) to write the report as JSON,
  3. CHECKS the raw output with code (format followed? locations copied? locations invented?),
  4. then makes the report safe: adds the uncertainty line and the "cannot be determined"
     line if the model left them out, keeps only valid background sentences, and removes
     source ids the model made up. The disclaimer is NOT in the JSON: the app adds it,
  5. saves everything to report_outputs/ and a summary table to model_comparison.csv.

The LLM never sees a tumor mask. It sees only the facts card and the retrieved text.
Only local models are used (Ollama). No external AI services.
"""
import argparse
import csv
import json
import re
import time
from pathlib import Path

OUT_DIR = Path("report_outputs")
SUMMARY_CSV = Path("model_comparison.csv")

# models to compare (pull each first:  ollama pull <name>)
MODELS = ["llama3.1:8b"]
MAX_BACKGROUND = 2   # at most 2 background sentences per report
BG_START = ("typically", "in general")
CHUNK_ID = re.compile(r"chunk_\d{4}")
BG_MIN_SUPPORT = 0.6   # share of a background sentence's content words that must appear in its cited passage
# imaging details must come from the facts card only; the card has none of these, so findings/impression must not contain them
IMAGING_TERMS = re.compile(r"hyperintens|hypointens|isointens|enhanc|\bT1\b|\bT2\b|FLAIR|\bDWI\b|diffusion|edema|oedema|necros|cystic|calcif|hemorrhag|haemorrhag|mass effect|invasion|\b\d+(\.\d+)?\s*(cm|mm)\b", re.I)

DISCLAIMER = "Decision support only. Not a diagnosis. Review by a qualified specialist is required."
UNCERTAIN_LINE = "Uncertain, specialist review recommended."
NO_LOCATION_LINE = "The location cannot be determined from a single image."

# the app's 12 regions (agreed with Zukhrof, 20 Dec 2026)
REGIONS = ["frontal lobe", "parietal lobe", "temporal lobe", "occipital lobe", "insula",
           "basal ganglia", "thalamus", "corpus callosum", "ventricles", "brainstem",
           "cerebellum", "sellar region"]
SIDES = ["left", "right", "midline", "bilateral"]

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

TOPIC_FOR_LABEL = {"glioma": "glioma", "meningioma": "meningioma", "pituitary": "pituitary"}


# ------------------------------------------------------------------ retrieval
def search_for_card(card, k=4):
    from retrieve import retrieve
    label = card["tumor_type"]["label"]
    if not card["tumor_present"] or label == "no_tumor":
        query = "normal brain MRI appearance no tumor report findings impression"
        topics = ["normal", "reporting", "general"]
    else:
        query = f"{label} MRI appearance imaging features report findings impression"
        topics = [TOPIC_FOR_LABEL[label], "who2021", "anatomy", "reporting", "general"]
    return retrieve(query, k=k, topics=topics)


# ------------------------------------------------------------------ prompt
def build_messages(card, passages):
    label = card["tumor_type"]["label"].replace("_", " ")
    rules = [
        "Use ONLY the facts card for the tumor type, side, region and volume. Never take a location or a number from the passages and never guess one.",
        "Use the passages only for general wording: what this tumor type typically looks like on MRI and how radiology reports are phrased. Do not invent findings about this patient.",
        "Write short, plain radiology-style sentences. One fact per sentence.",
    ]
    if card["input_type"] == "2d_image" or card["hemisphere"] == "cannot_verify":
        rules.append(f'This is a single 2D image. Include the sentence: "{NO_LOCATION_LINE}" and mention no side or region.')
    if not card["tumor_present"]:
        rules.append("No tumor is present. Write NO sentence about location, side, region or volume. Say that no tumor is seen.")
    if card["tumor_type"]["uncertain"]:
        rules.append(f'The result is uncertain. Include in the impression: "{UNCERTAIN_LINE}"')
    rules.append("Findings and impression must NOT describe signal, enhancement, edema, necrosis, size or any other imaging detail. The facts card has none, so state only the tumor type, side, region and volume it gives.")
    if card["hemisphere"] in SIDES:
        rules.append(f'State the side exactly as the card gives it: "{card["hemisphere"]}".')
    rules.append("Do not write any disclaimer sentence; it is added automatically.")
    if card["tumor_present"]:
        rules.append(f'Also write a "background" list of at most {MAX_BACKGROUND} sentences. Each sentence is GENERAL knowledge about this tumor TYPE taken from a passage, starts with "Typically" or "In general", and ends with the id of the passage it came from, for example [chunk_0123]. Keep every qualifier from the passage (grade, subtype, "some", "often", "low-grade") and never turn "some" or "most" into "all". Never mention left, right, bilateral, midline or any brain region in the background, and never describe this patient there.')
    else:
        rules.append('Leave "background" as an empty list.')

    sources = "\n\n".join(f"[{p['id']}] {p['text']}" for p in passages)
    system = ("You write short radiology-style MRI reports for a decision-support research prototype.\n"
              "Rules:\n- " + "\n- ".join(rules) + "\n\n"
              'Reply with JSON only, in exactly this shape:\n'
              '{"findings": ["sentence", "..."], "impression": ["sentence", "..."], "background": ["Typically ... [chunk_0001]"], "sources": ["chunk_0001"]}\n'
              '"sources" lists only the passage ids you actually cited in "background".')
    user = (f"FACTS CARD (tumor: {label}):\n{json.dumps(card, indent=1)}\n\n"
            f"PASSAGES:\n{sources}\n\nWrite the report JSON now.")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ------------------------------------------------------------------ call the model
SEED = 42
MODEL_OPTIONS_TEXT = "temperature=0.2;num_ctx=4096;seed=42;format=json"


def call_llm(model, messages, unload=False):
    """Ask the local model. Retries after a GPU hiccup. unload=True frees GPU memory afterwards
    (only needed when several models are compared in one run on a small GPU)."""
    import ollama
    t0 = time.time()
    for attempt in range(1, 4):
        try:
            res = ollama.chat(model=model, messages=messages, format="json",
                              options={"temperature": 0.2, "num_ctx": 4096, "seed": SEED},
                              keep_alive=0 if unload else "10m")
            break
        except ollama.ResponseError as e:
            if attempt == 3:
                raise
            print(f"\n  Ollama error ({str(e)[:60]}...). Waiting 20 s and trying again ({attempt}/3)")
            time.sleep(20)
    return res["message"]["content"], round(time.time() - t0, 1)


# ------------------------------------------------------------------ checks
def words_in(text, vocab):
    t = text.lower()
    return {v for v in vocab if re.search(r"\b" + re.escape(v) + r"\b", t)}


def parse_report(raw):
    """Return (report_dict or None, format_ok)."""
    try:
        r = json.loads(raw)
    except Exception:
        return None, False
    ok = (isinstance(r, dict)
          and isinstance(r.get("findings"), list) and isinstance(r.get("impression"), list)
          and isinstance(r.get("sources"), list)
          and all(isinstance(s, str) for s in r["findings"] + r["impression"]))
    if ok:
        bg = r.get("background", [])
        if not isinstance(bg, list) or not all(isinstance(s, str) for s in bg):
            ok = False
    if ok:
        r.setdefault("background", [])
    return (r if ok else None), ok


STOP = set("this that with from have been were which their there these those also than then into when what such more most only some often typically general".split())


def content_words(text):
    return {w for w in re.findall(r"[a-z0-9]{4,}", text.lower()) if w not in STOP}


QUALIFIERS = re.compile(r"\bH3[\w-]*|\bK27M|\bIDH[\w-]*|1p/19q|\bBRAF\w*|\bMGMT\w*|\bEGFR\w*|\bwild[- ]type|\bmutant|\bmutated|\bsubtype\w*|\b(?:lower|low|high)[- ]grade|\bgrade\s*[1-4IV]+\b|\bpediatric|\bpaediatric|\bchild\w*|\binfant\w*|\belderly|\brare\w*|\bsome\b|\bhalf\b|\bup to \d+\s*%", re.I)


def best_source_sentence(sentence, text):
    """The sentence of the passage that shares the most content words with the background sentence."""
    mine = content_words(CHUNK_ID.sub("", sentence))
    best, best_n = "", 0
    for cand in re.split(r"(?<=[.!?])\s+", text):
        n = len(mine & content_words(cand))
        if n > best_n:
            best, best_n = cand, n
    return best


def background_problems(sentence, passage_ids, passage_text=None):
    """What is wrong with one background sentence? (empty list = fine)"""
    probs = []
    if not sentence.strip().lower().startswith(BG_START):
        probs.append("start")
    ids = CHUNK_ID.findall(sentence)
    if not ids:
        probs.append("no_id")
    elif any(i not in set(passage_ids) for i in ids):
        probs.append("bad_id")
    if words_in(sentence, SIDES) or words_in(sentence, REGIONS):
        probs.append("place_word")   # background must be general, never about a side or region
    if passage_text and ids and all(i in passage_text for i in ids):
        mine = content_words(CHUNK_ID.sub("", sentence))
        theirs = set().union(*(content_words(passage_text[i]) for i in ids))
        if mine and len(mine & theirs) / len(mine) < BG_MIN_SUPPORT:
            probs.append("weak_support")  # sentence says things the cited passage does not
        else:
            # a qualifier in the source sentence (a subtype, a grade, "some") must not be lost
            src = " ".join(best_source_sentence(sentence, passage_text[i]) for i in ids)
            lost = {m.group(0).lower() for m in QUALIFIERS.finditer(src)} - {m.group(0).lower() for m in QUALIFIERS.finditer(sentence)}
            if lost:
                probs.append("lost_qualifier")
    return probs


def check_report(card, report, passage_ids=(), passage_text=None):
    """Count how well the raw report follows the facts card."""
    text = " ".join(report["findings"] + report["impression"])  # background is checked separately
    allowed_regions = set(card["regions"])
    allowed_sides = {card["hemisphere"]} if card["hemisphere"] in SIDES else set()
    found_regions = words_in(text, REGIONS)
    found_sides = words_in(text, SIDES)

    copied = len(found_regions & allowed_regions) + len(found_sides & allowed_sides)
    invented = len(found_regions - allowed_regions) + len(found_sides - allowed_sides)

    vol_ok = True
    if card["volume_ml"] is not None:
        vol_ok = str(card["volume_ml"]) in text
    elif re.search(r"\b\d+(\.\d+)?\s*ml\b", text.lower()):
        invented += 1  # a volume was written although the card has none

    bg = report.get("background", [])
    bg_bad = sum(1 for sent in bg if background_problems(sent, passage_ids, passage_text))

    return {
        "locations_copied": copied,
        "locations_expected": len(allowed_regions) + len(allowed_sides),
        "locations_invented": invented,
        "volume_ok": vol_ok,
        "sources_invalid": len([x for x in report["sources"] if x not in set(passage_ids)]),
        "findings_unsupported": sum(1 for x in report["findings"] + report["impression"] if IMAGING_TERMS.search(x)),
        "background_count": len(bg),
        "background_invalid": bg_bad + max(0, len(bg) - MAX_BACKGROUND),
        "disclaimer_written_by_model": DISCLAIMER.lower() in (text + " " + " ".join(bg)).lower(),
        "uncertain_line_present": UNCERTAIN_LINE.lower().rstrip(".") in text.lower(),
        "no_location_line_present": "cannot be determined" in text.lower(),
    }


def finalize(card, report, model, passage_ids=(), passage_text=None):
    """Make the report safe: add what the rules require, keep only valid background."""
    text = " ".join(report["findings"] + report["impression"]).lower()
    findings, impression = list(report["findings"]), list(report["impression"])
    if (card["input_type"] == "2d_image" or card["hemisphere"] == "cannot_verify") and "cannot be determined" not in text:
        findings.append(NO_LOCATION_LINE)
    if card["tumor_type"]["uncertain"] and UNCERTAIN_LINE.lower().rstrip(".") not in text:
        impression.append(UNCERTAIN_LINE)
    # the app adds the disclaimer itself, so it must not appear in the JSON
    findings = [x for x in findings if DISCLAIMER.lower() not in x.lower() and not IMAGING_TERMS.search(x)]
    impression = [x for x in impression if DISCLAIMER.lower() not in x.lower() and not IMAGING_TERMS.search(x)]

    background = []
    if card["tumor_present"]:
        background = [x.strip() for x in report.get("background", [])
                      if not background_problems(x, passage_ids, passage_text)][:MAX_BACKGROUND]
    cited = []
    for x in background:
        for i in CHUNK_ID.findall(x):
            if i not in cited:
                cited.append(i)
    return {"findings": findings, "impression": impression, "background": background,
            "sources": cited,  # only ids that are really cited in a kept background sentence
            "model": model}


# ------------------------------------------------------------------ main
def prompt_hash():
    """Short fingerprint of the prompt code, saved in every output so you can show the prompt was frozen."""
    import hashlib, inspect
    src = inspect.getsource(build_messages) + MODEL_OPTIONS_TEXT
    return hashlib.sha256(src.encode("utf-8")).hexdigest()[:12]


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
