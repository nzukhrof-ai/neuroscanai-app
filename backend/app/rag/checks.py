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

# D169: a qualifier the passage writes before a tumor word must stay before it.
# D170 adds the narrowing words of a subset ("cystic pituitary adenomas", "recurrent tumors").
_QUALIFIER_WORDS = (
    r"(?:high|low|lower|higher)[- ]grade|(?:WHO\s+)?grade\s*(?:[1-4]|I{1,3}|IV)|"
    r"atypical|anaplastic|malignant|benign|large|giant|small|p(?:a)?ediatric|childhood|adult|"
    r"recurrent|diffuse|invasive|(?:non[- ]?)?functioning|(?:hormone[- ])?secreting|"
    r"IDH[- ](?:mutant|wild[- ]?type)|cystic|solid|necrotic|ha?emorrhagic|calcified|"
    r"(?:non[- ]?)?enhancing|aggressive|multiple|residual|metastatic|incidental|(?:a)?symptomatic"
)
# The tumor types, and since D170 the general nouns a subset can narrow ("large tumors").
_TUMOR_WORDS = (
    r"glioma|glioblastoma|astrocytoma|oligodendroglioma|meningioma|adenoma|macroadenoma|"
    r"microadenoma|tumou?r|lesion|neoplasm"
)
_TUMOR_NOUN = rf"(?:(?:{_TUMOR_WORDS})s?|mass(?:es)?)"
TUMOR_WORD = re.compile(rf"\b{_TUMOR_NOUN}\b", re.IGNORECASE)
# The qualifier, then at most two other words ("large pituitary adenomas"), then the tumor word.
QUALIFIED_TUMOR = re.compile(
    rf"\b(?P<qual>{_QUALIFIER_WORDS})\s+(?:[\w-]+\s+){{0,2}}?(?P<tumor>{_TUMOR_NOUN})\b",
    re.IGNORECASE,
)
# D170: a background sentence must closely match one source sentence in both directions: at least
# this share of its content words in that sentence, and of that sentence's content words in it.
BG_MATCH_BOTH_WAYS = 0.6
# D170: a source sentence that refers back ("these tumors") is about something said before it.
# D171-RAG adds them/their/it/its: "Approximately half of them has a fluid-fluid level" (chunk_0447)
# is about the macroadenomas of the sentence before, not about pituitary adenomas in general.
REFERS_BACK = re.compile(r"\b(?:these|this|such|those|they|them|their|it|its)\b", re.IGNORECASE)
# D171-RAG: the subject of a sentence is the words before its first verb (or a frequency word:
# "Meningiomas typically appear"), after the last comma ("In the context of glial tumors,
# high-grade gliomas (HGGs) are ...").
_OPENER = re.compile(r"^\s*(?:typically|in general)\b\s*,?\s*", re.IGNORECASE)
_SUBJECT_END = re.compile(
    r"\b(?:are|is|was|were|appears?|presents?|has|have|shows?|occurs?|accounts?|represents?|"
    r"remains?|tends?|arises?|can|may|might|could|causes?|demonstrates?|exhibits?|contains?|"
    r"constitutes?|comprises?|makes?|affects?|grows?|develops?|includes?|carry|carries|displays?|"
    r"typically|often|usually|commonly|generally|frequently|rarely|mostly)\b",
    re.IGNORECASE,
)
_COPULA = re.compile(r"(?:are|is|was|were)", re.IGNORECASE)
# "gliomas are high-grade gliomas": right after the verb, a qualified form of the subject's noun.
_REDEFINED = re.compile(
    rf"\s*(?:an?\s+|the\s+)?(?:{_QUALIFIER_WORDS})\s+(?:[\w-]+\s+){{0,2}}?(?P<tumor>{_TUMOR_NOUN})\b",
    re.IGNORECASE,
)
# D169: allowed in a background sentence only if the cited passage uses the same word.
GENERALISING = (
    "typically", "usually", "generally", "commonly", "often", "most", "all", "always", "never",
)  # fmt: skip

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
    """The sentence of the passage that shares the most content words with the background one.
    On a tie, every tied sentence (joined): any of them may be the source, so the qualifiers of
    each must be kept (D169)."""
    return " ".join(best_source_sentences(sentence, text))


def best_source_sentences(sentence: str, text: str) -> list[str]:
    """best_source_sentence, one entry per tied sentence."""
    mine = content_words(CHUNK_ID.sub("", sentence))
    best: list[str] = []
    best_n = 0
    for cand in re.split(r"(?<=[.!?])\s+", text):
        n = len(mine & content_words(cand))
        if n > best_n:
            best, best_n = [cand], n
        elif n == best_n and n > 0:
            best.append(cand)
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
        # The passage sentence it came from: a qualifier there (a subtype, a grade, "some") must
        # not be lost, and one written before the tumor word must stay before it (D169).
        src = " ".join(best_source_sentence(sentence, passage_text[i]) for i in ids)
        had = {m.group(0).lower() for m in QUALIFIERS.finditer(src)}
        kept = {m.group(0).lower() for m in QUALIFIERS.finditer(sentence)}
        if not matches_both_ways(sentence, [passage_text[i] for i in ids]):
            probs.append("loose_match")  # D170
        if had - kept or qualifier_moved(sentence, src):
            probs.append("qualifier_lost")
        if REFERS_BACK.search(src):
            probs.append("refers_back")  # D170: "these tumors ..." is about what came before
        sources = [s for i in ids for s in best_source_sentences(sentence, passage_text[i])]
        probs += subject_problems(sentence, sources)  # D171-RAG
        passage = " ".join(passage_text[i] for i in ids)
        if generalising_words(sentence) - words_in(passage, GENERALISING):
            probs.append("overgeneralised")  # D169
    return probs


def _tumor_noun(word: str) -> str:
    """gliomas -> glioma, masses -> mass, tumours -> tumor (the tumor word, singular)."""
    lowered = word.lower().replace("tumour", "tumor")
    return lowered.removesuffix("es") if lowered.endswith("masses") else lowered.removesuffix("s")


def source_sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def matches_both_ways(sentence: str, passages: Sequence[str]) -> bool:
    """True when one sentence of the cited passages holds at least BG_MATCH_BOTH_WAYS of the
    background sentence's content words, and the background sentence holds at least that share of
    the source sentence's content words (D170): the meaning cannot drift from one sentence."""
    mine = content_words(CHUNK_ID.sub("", sentence))
    if not mine:
        return False
    for text in passages:
        for source in source_sentences(text):
            theirs = content_words(source)
            shared = len(mine & theirs)
            if theirs and min(shared / len(mine), shared / len(theirs)) >= BG_MATCH_BOTH_WAYS:
                return True
    return False


def qualified_tumor_words(text: str) -> dict[str, set[str]]:
    """For each tumor word, the qualifiers written before it ("high-grade gliomas",
    "atypical meningiomas", "large pituitary adenomas"): {"glioma": {"high-grade"}}."""
    found: dict[str, set[str]] = {}
    for m in QUALIFIED_TUMOR.finditer(text):
        found.setdefault(_tumor_noun(m.group("tumor")), set()).add(
            re.sub(r"\s+", " ", m.group("qual").lower())
        )
    return found


def qualifier_moved(sentence: str, source: str) -> bool:
    """True when the source puts a qualifier before a tumor word and the sentence names that
    tumor word without one of those qualifiers before it (D169): "high-grade gliomas are among the
    most aggressive" -> "gliomas are high-grade and aggressive"."""
    required = qualified_tumor_words(source)
    present = qualified_tumor_words(sentence)
    for m in TUMOR_WORD.finditer(sentence):
        noun = _tumor_noun(m.group(0))
        if noun in required and not required[noun] & present.get(noun, set()):
            return True
    return False


def sentence_subject(sentence: str) -> tuple[str, str, str] | None:
    """(subject, verb, rest) of a sentence, without its opening "Typically," or "In general,":
    the words before the first verb, after the last comma. None when neither a verb nor an early
    tumor word is found."""
    text = re.sub(r"\s*\[[^\]]*\]", "", CHUNK_ID.sub("", sentence))
    text = _OPENER.sub("", text)
    m = _SUBJECT_END.search(text)
    if m is None:
        # A verb not in the list ("Large pituitary adenomas compress ..."): the words up to the
        # first tumor word, when it is among the first six words.
        noun = TUMOR_WORD.search(text)
        if noun is None or len(text[: noun.start()].split()) > 5:
            return None
        return text[: noun.end()].rsplit(",", 1)[-1].strip(), "", text[noun.end() :]
    subject = text[: m.start()].rsplit(",", 1)[-1].strip()
    return (subject, m.group(0), text[m.end() :]) if subject else None


def subject_tumor(subject: str) -> tuple[str, set[str]] | None:
    """The subject's tumor word (its last one, singular) with the qualifiers written before it:
    "high-grade gliomas (HGGs)" -> ("glioma", {"high-grade"}). None without a tumor word."""
    nouns = TUMOR_WORD.findall(subject)
    if not nouns:
        return None
    noun = _tumor_noun(nouns[-1])
    return noun, qualified_tumor_words(subject).get(noun, set())


def subject_problems(sentence: str, sources: Sequence[str]) -> list[str]:
    """D171-RAG. "subject_mismatch": the background sentence's subject is not the source
    sentence's: another tumor word ("pituitary adenomas" for the source's "macroadenomas") or other
    qualifiers ("gliomas" for the source's "high-grade gliomas"). "redefinition": the sentence
    says "X are <qualifier> X" ("gliomas are high-grade gliomas")."""
    parsed = sentence_subject(sentence)
    mine = subject_tumor(parsed[0]) if parsed else None
    if parsed is None or mine is None:
        return []
    probs = []
    redefined = _REDEFINED.match(parsed[2])
    if (
        _COPULA.fullmatch(parsed[1])
        and redefined
        and _tumor_noun(redefined.group("tumor")) == mine[0]
    ):
        probs.append("redefinition")
    for source in sources:
        their_parse = sentence_subject(source)
        theirs = subject_tumor(their_parse[0]) if their_parse else None
        if theirs is not None and theirs != mine:
            probs.append("subject_mismatch")
            break
    return probs


def generalising_words(sentence: str) -> set[str]:
    """The generalising words of a background sentence, without its required opening word:
    the prompt makes every sentence start "Typically" or "In general" (D162, D169)."""
    text = CHUNK_ID.sub("", sentence).strip()
    text = re.sub(r"^\s*typically\b", "", text, flags=re.IGNORECASE)
    return words_in(text, GENERALISING)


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
