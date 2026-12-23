"""Checks on a report the local LLM wrote (PR #19): parse it, measure it, keep only safe background.

parse_report reads the model's JSON. check_report measures how well the raw report follows the
facts card (locations copied or invented, volume right, sources valid): these are the numbers of
the 38-card test. background_problems says what is wrong with one background sentence. finalize
is the ml/rag scripts' clean-up of a report; the app's own, stricter safety rules build on these
checks (Part B).

Region and side words come from the app's one list (app/inference/contract.py), the same twelve
regions the prompt was written for.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from app.inference.contract import Region
from app.rag.prompt import MAX_BACKGROUND, NO_LOCATION_LINE, SIDES, UNCERTAIN_LINE

BG_START = ("typically", "in general")
CHUNK_ID = re.compile(r"chunk_\d{4}")
BG_MIN_SUPPORT = 0.6  # share of a background sentence's content words found in its cited passage
# Content words: 4 letters or more, not in STOP (so "are", "and", "the" never count).
# Imaging details must come from the facts card only; the card has none of these, so findings and
# impression must not contain them.
IMAGING_TERMS = re.compile(
    r"hyperintens|hypointens|isointens|enhanc|\bT1\b|\bT2\b|FLAIR|\bDWI\b|diffusion|edema|oedema|"
    r"necros|cystic|calcif|hemorrhag|haemorrhag|mass effect|invasion|\b\d+(\.\d+)?\s*(cm|mm)\b",
    re.IGNORECASE,
)
# The app's disclaimer (app/schemas/scans.py; a test keeps the two equal). The model must not write
# it: the app adds it.
DISCLAIMER = "Decision support only. Not a diagnosis. Review by a qualified specialist is required."
REGIONS = [r.value for r in Region]

_STOP_WORDS = (
    "this that with from have been were which their there these those also than then into when "
    "what such more most only some often typically general"
)
STOP = frozenset(_STOP_WORDS.split())
QUALIFIERS = re.compile(
    r"\bH3[\w-]*|\bK27M|\bIDH[\w-]*|1p/19q|\bBRAF\w*|\bMGMT\w*|\bEGFR\w*|\bwild[- ]type|\bmutant|"
    r"\bmutated|\bsubtype\w*|\b(?:lower|low|high)[- ]grade|\bgrade\s*[1-4IV]+\b|\bpediatric|"
    r"\bpaediatric|\bchild\w*|\binfant\w*|\belderly|\brare\w*|\bsome\b|\bhalf\b|\bup to \d+\s*%",
    re.IGNORECASE,
)

Report = dict[str, Any]


def words_in(text: str, vocab: Iterable[str]) -> set[str]:
    t = text.lower()
    return {v for v in vocab if re.search(r"\b" + re.escape(v) + r"\b", t)}


def parse_report(raw: str) -> tuple[Report | None, bool]:
    """Return (report or None, format followed)."""
    try:
        r = json.loads(raw)
    except ValueError:
        return None, False
    ok = (
        isinstance(r, dict)
        and isinstance(r.get("findings"), list)
        and isinstance(r.get("impression"), list)
        and isinstance(r.get("sources"), list)
        and all(isinstance(s, str) for s in r["findings"] + r["impression"])
    )
    if ok:
        bg = r.get("background", [])
        if not isinstance(bg, list) or not all(isinstance(s, str) for s in bg):
            ok = False
    if ok:
        r.setdefault("background", [])
    return (r if ok else None), ok


def content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{4,}", text.lower()) if w not in STOP}


def best_source_sentence(sentence: str, text: str) -> str:
    """The sentence of the passage that shares the most content words with the background one."""
    mine = content_words(CHUNK_ID.sub("", sentence))
    best, best_n = "", 0
    for cand in re.split(r"(?<=[.!?])\s+", text):
        n = len(mine & content_words(cand))
        if n > best_n:
            best, best_n = cand, n
    return best


def background_problems(
    sentence: str,
    passage_ids: Sequence[str],
    passage_text: Mapping[str, str] | None = None,
) -> list[str]:
    """What is wrong with one background sentence (an empty list means nothing)."""
    probs = []
    if not sentence.strip().lower().startswith(BG_START):
        probs.append("start")
    ids = CHUNK_ID.findall(sentence)
    if not ids:
        probs.append("no_id")
    elif any(i not in set(passage_ids) for i in ids):
        probs.append("bad_id")
    if words_in(sentence, SIDES) or words_in(sentence, REGIONS):
        probs.append("place_word")  # background is general, never about a side or region
    if passage_text and ids and all(i in passage_text for i in ids):
        mine = content_words(CHUNK_ID.sub("", sentence))
        theirs = set().union(*(content_words(passage_text[i]) for i in ids))
        if mine and len(mine & theirs) / len(mine) < BG_MIN_SUPPORT:
            probs.append("unsupported_background")  # under 60% of its words in the cited passage
        else:
            # a qualifier in the source sentence (a subtype, a grade, "some") must not be lost
            src = " ".join(best_source_sentence(sentence, passage_text[i]) for i in ids)
            had = {m.group(0).lower() for m in QUALIFIERS.finditer(src)}
            kept = {m.group(0).lower() for m in QUALIFIERS.finditer(sentence)}
            if had - kept:
                probs.append("lost_qualifier")
    return probs


def check_report(
    card: Mapping[str, Any],
    report: Report,
    passage_ids: Sequence[str] = (),
    passage_text: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Count how well the raw report follows the facts card."""
    text = " ".join(report["findings"] + report["impression"])  # background is checked apart
    allowed_regions = set(card["regions"] or [])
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
        "findings_unsupported": sum(
            1 for x in report["findings"] + report["impression"] if IMAGING_TERMS.search(x)
        ),
        "background_count": len(bg),
        "background_invalid": bg_bad + max(0, len(bg) - MAX_BACKGROUND),
        "disclaimer_written_by_model": DISCLAIMER.lower() in (text + " " + " ".join(bg)).lower(),
        "uncertain_line_present": UNCERTAIN_LINE.lower().rstrip(".") in text.lower(),
        "no_location_line_present": "cannot be determined" in text.lower(),
    }


def cited_ids(background: Iterable[str]) -> list[str]:
    """The passage ids cited in background sentences, in order, each once."""
    cited: list[str] = []
    for sentence in background:
        for i in CHUNK_ID.findall(sentence):
            if i not in cited:
                cited.append(i)
    return cited


def finalize(
    card: Mapping[str, Any],
    report: Report,
    model: str,
    passage_ids: Sequence[str] = (),
    passage_text: Mapping[str, str] | None = None,
) -> Report:
    """The ml/rag scripts' clean-up: add what the rules require, keep only valid background."""
    text = " ".join(report["findings"] + report["impression"]).lower()
    findings, impression = list(report["findings"]), list(report["impression"])
    no_location = card["input_type"] == "2d_image" or card["hemisphere"] == "cannot_verify"
    if no_location and "cannot be determined" not in text:
        findings.append(NO_LOCATION_LINE)
    if card["tumor_type"]["uncertain"] and UNCERTAIN_LINE.lower().rstrip(".") not in text:
        impression.append(UNCERTAIN_LINE)
    # the app adds the disclaimer itself, so it must not appear in the JSON
    findings = [
        x for x in findings if DISCLAIMER.lower() not in x.lower() and not IMAGING_TERMS.search(x)
    ]
    impression = [
        x for x in impression if DISCLAIMER.lower() not in x.lower() and not IMAGING_TERMS.search(x)
    ]

    background: list[str] = []
    if card["tumor_present"]:
        background = [
            x.strip()
            for x in report.get("background", [])
            if not background_problems(x, passage_ids, passage_text)
        ][:MAX_BACKGROUND]
    return {
        "findings": findings,
        "impression": impression,
        "background": background,
        "sources": cited_ids(background),  # only ids really cited in a kept background sentence
        "model": model,
    }
