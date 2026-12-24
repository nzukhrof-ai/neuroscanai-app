"""The claim extractor: which checkable statements one report sentence makes (D131).

Rule-based and deterministic on purpose: it is the checker, so it must not guess like the writer.
For each sentence it returns location claims (a side paired with a region in the same phrase),
volumes in millilitres, sizes as the largest diameter in millimetres, and midline crossing. Each
claim has its own polarity (negated or affirmed) and certainty (hedged or definite), read only from
its own phrase, and the character span it was read from. The rules are in
ml/evaluation/claims/README.md; region names come from the one list in app/inference/contract.py.

How it works, in order:
1. Words that look like claims but are not about the tumor are blanked out (replaced by spaces, so
   offsets stay put): midline shift, the horns of the ventricles, sinuses and skull bones.
2. Midline crossing, regions, sizes and volumes are found.
3. The sentence is cut into phrases at ";", "but", "whereas" and the like, and at ",", "and" and
   "or" unless what follows only continues a list of regions ("the thalamus and basal ganglia").
4. A side belongs to a region only when it stands right before it ("right frontal lobe",
   "left-sided caudate nucleus") or right after it ("on the left"). Midline structures take only
   "midline". A side left over makes a side-only claim when it names a hemisphere or a lesion.
5. Negation and hedging words act forwards, on the claims after them in the same phrase. A region
   that is the subject of its phrase also takes them from its predicate ("the pons is not
   involved", "involvement of the insula cannot be excluded").
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise

from app.inference.contract import (
    MIDLINE_WORDS,
    REGION_PREFIXES,
    REGION_WORDS,
    Hemisphere,
    Region,
)
from app.reports.contract import Certainty, Claim, ClaimType, Polarity

_FLAGS = re.IGNORECASE


def _alternatives(words: Iterable[str]) -> str:
    """Longest first, so "lateral ventricle" wins over "ventricle"; a space matches any spaces."""
    ordered = sorted(set(words), key=len, reverse=True)
    return "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in ordered)


def _words(*words: str) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + _alternatives(words) + r")\b", _FLAGS)


_NUMBER = r"\d+(?:\.\d+)?"
_SIDE = r"(?:left|right)(?:[-\s]+sided)?"
# Words that may stand between a side and its region: "left posterior temporal lobe".
_MODIFIER = (
    r"(?:superior|inferior|anterior|posterior|medial|lateral|mesial|deep|high|upper|lower|"
    r"parasagittal|dorsal|ventral|central|cortical|subcortical|para-?median)"
)
_TUMOR_NOUN = (
    r"(?:lesions?|mass(?:es)?|tumou?rs?|nodules?|neoplasms?|growths?|abnormalit(?:y|ies)|"
    r"foc(?:us|i)|components?|enhancement|gliomas?|glioblastomas?|meningiomas?|adenomas?|"
    r"metastas(?:is|es))"
)
# The words after a region word that still belong to its name: "frontal lobe", "insular cortex".
_TAIL = re.compile(
    r"(?:[\s-]+(?:lobes?|regions?|cortex|cortices|convexity|convexities|gyrus|gyri|poles?|"
    r"operculum|white\s+matter|hemispheres?|nucleus|nuclei|area|territory|vermis|turcica))*",
    _FLAGS,
)

# 1. Not about where the tumor is (README, "Not checkable claims").
# Midline shift, with its amount and direction, however it is written (v1.1, D136): "4 mm of
# midline shift to the right", "midline shift measures 10 mm toward the left", "the midline is
# shifted by 8 mm". Its amount is never a size or volume of the tumor.
_LENGTH_UNIT = r"(?:mm|cm|millimet(?:er|re)s?|centimet(?:er|re)s?)\b"
_SHIFT_CORE = (
    rf"(?:\b{_NUMBER}\s*-?\s*{_LENGTH_UNIT}\s+(?:of\s+)?)?"
    r"(?:\b(?:rightward|leftward|left-?ward|right-?ward|mild|minimal|slight|significant|"
    r"marked|subtle|small|moderate|severe)\s+)*"
    r"\b(?:midline\s+shift|(?:shift|deviation|displacement)\s+of\s+(?:the\s+)?midline(?:\s+structures)?|"
    r"midline(?:\s+structures)?\s+(?:(?:is|are|was|were)\s+)?(?:(?:mildly|slightly|minimally|markedly)\s+)?"
    r"(?:shifted|displaced|deviated)|(?:rightward|leftward)\s+shift|subfalcine\s+herniation)"
)
_SHIFT_DIRECTION = (
    r"(?:\s*,?\s+(?:(?:is|was)\s+)?(?:seen\s+|noted\s+|present\s+|directed\s+)?"
    r"(?:to(?:wards?)?|toward)\s+(?:the\s+)?(?:left|right)(?:\s+side)?\b)?"
)


def _shift_amount(words: str) -> str:
    return (
        rf"(?:\s*,?\s+(?:(?:{words}|approximately|about|up\s+to|nearly|roughly)\s+)*"
        rf"{_NUMBER}\s*-?\s*{_LENGTH_UNIT})?"
    )


_PARTICIPLE = r"of|by|at|measuring|measured\s+at|estimated\s+at"
# "Midline shift measures 10 mm": the shift is the subject, so the amount is its own.
_SHIFT_AS_SUBJECT = re.compile(
    _SHIFT_CORE
    + _shift_amount(_PARTICIPLE + r"|measures|measured|is|was|amounts\s+to")
    + _SHIFT_DIRECTION
    + _shift_amount(_PARTICIPLE),
    _FLAGS,
)
# "The mass causing midline shift measures 3 cm": the 3 cm is the mass's size.
_SHIFT_AS_OBJECT = re.compile(
    _SHIFT_CORE + _shift_amount(_PARTICIPLE) + _SHIFT_DIRECTION + _shift_amount(_PARTICIPLE),
    _FLAGS,
)
_CAUSES_BEFORE = re.compile(
    r"\b(?:caus\w*|produc\w*|creat\w*|exert\w*|with|without|result\w*\s+in|lead\w*\s+to)\s+"
    r"(?:(?:a|an|the|some|associated)\s+)*$",
    _FLAGS,
)


def _midline_shifts(sentence: str) -> list[tuple[int, int]]:
    spans = []
    for match in _SHIFT_AS_SUBJECT.finditer(sentence):
        if _CAUSES_BEFORE.search(sentence[: match.start()]):
            match = _SHIFT_AS_OBJECT.match(sentence, match.start())  # type: ignore[assignment]
        spans.append((match.start(), match.end()))
    return spans


_NOT_CLAIMS = [
    # The horns of the lateral ventricles: "the frontal horn of the right lateral ventricle".
    re.compile(
        rf"(?:\b{_SIDE}\s+|\bboth\s+|\bbilateral\s+)?\b(?:frontal|temporal|occipital)\s+horns?\b"
        rf"(?:\s+of\s+the\s+(?:{_SIDE}\s+|both\s+)?(?:lateral\s+)?ventricles?)?",
        _FLAGS,
    ),
    # Outside the brain: sinuses, bones, scalp; and "temporal" in the sense of time.
    re.compile(
        rf"(?:\b{_SIDE}\s+)?\b(?:frontal|parietal|temporal|occipital|sphenoid)\s+"
        r"(?:sinus(?:es)?|bones?|scalp|calvari\w*|squama|skull|air\s+cells)\b",
        _FLAGS,
    ),
    re.compile(
        r"\btemporal\s+(?:evolution|change|changes|progression|course|relationship)\b", _FLAGS
    ),
]
# A comparison with an earlier study makes no claim about this scan.
_COMPARISON = re.compile(
    r"\b(?:prior|previous|earlier|preceding|last)\s+(?:study|studies|exam|examination|scan|mri|"
    r"imaging)\b|\bcompared\s+(?:with|to)\b|\bin\s+comparison\s+(?:with|to)\b|"
    r"\binterval\s+(?:change|increase|decrease|growth|enlargement|reduction)\b",
    _FLAGS,
)
# A phrase that says something cannot be told makes no claim.
_UNDETERMINED = re.compile(
    r"\b(?:cannot|can\s*not|can't|could\s+not)\s+be\s+(?:determined|verified|assessed|established|"
    r"confirmed|evaluated|measured|localized|localised)\b|"
    r"\bnot\s+(?:be\s+)?(?:determinable|verifiable|assessable)\b|"
    r"\bunable\s+to\s+(?:determine|verify|assess)\b|\bindeterminate\b",
    _FLAGS,
)

# 2. What is claimed.
_CROSSING = re.compile(
    r"\b(?:(?:extend|spread|grow)\w*\s+|extension\s+)?"
    r"(?:cross(?:es|ed|ing)?|across|travers(?:es|ed|ing)|transgress(?:es|ed|ing))\s+"
    r"(?:over\s+)?(?:the\s+)?midline\b|\bmidline\s+crossing\b",
    _FLAGS,
)
_REGION_WORD = {w.lower(): region for region, words in REGION_WORDS.items() for w in words}
_REGION = re.compile(r"\b(?:" + _alternatives(_REGION_WORD) + r")\b", _FLAGS)
_COMPOUND = re.compile(
    r"\b(?:(?:"
    + "|".join(REGION_PREFIXES)
    + r")-?)+(?:frontal|parietal|temporal|occipital|insular)\b",
    _FLAGS,
)
_COMPOUND_PART = re.compile(
    "|".join([*REGION_PREFIXES, "frontal", "parietal", "temporal", "occipital", "insular"]), _FLAGS
)
_MIDLINE_WORD = _words(*MIDLINE_WORDS)
_VOLUME = re.compile(
    rf"\b({_NUMBER})\s*(?:ml|cc|cm3|cm³|cm\^3|cubic\s+centimet(?:er|re)s?|millilit(?:er|re)s?)"
    r"(?![a-z0-9])",
    _FLAGS,
)
_UNIT = r"(cm|mm|centimet(?:er|re)s?|millimet(?:er|re)s?)(?!\s*(?:3|³|\^3))(?![a-z0-9])"
_DIMENSIONS = re.compile(
    rf"\b({_NUMBER})(?:\s*(?:cm|mm))?\s*(?:x|\u00d7|\*|by)\s*({_NUMBER})(?:\s*(?:cm|mm))?"
    rf"(?:\s*(?:x|\u00d7|\*|by)\s*({_NUMBER}))?\s*{_UNIT}",
    _FLAGS,
)
_RANGE = re.compile(rf"\b({_NUMBER})\s*(?:-|\u2013|to)\s*({_NUMBER})\s*{_UNIT}", _FLAGS)
_LENGTH = re.compile(rf"\b({_NUMBER})\s*(?:-\s*)?{_UNIT}", _FLAGS)
# Lengths that are not the tumor's size: slice thickness, distances.
_NOT_SIZE_AFTER = re.compile(
    r"\s*(?:slices?|sections?|thick|from|away|beyond|below|above|deep\s+to|lateral\s+to|"
    r"medial\s+to|anterior\s+to|posterior\s+to|of\s+(?:the\s+)?(?:midline|shift))\b",
    _FLAGS,
)
_NOT_SIZE_BEFORE = re.compile(
    r"\b(?:(?:slice|section)s?(?:\s+thickness)?|thickness|spacing|resolution)(?:\s+(?:is|was|of))?"
    r"(?:\s+(?:approximately|about))?\s*$",
    _FLAGS,
)

# 3. Phrases.
_HARD_SPLIT = re.compile(
    r";|:|\(|\)|\bbut\b|\bwhereas\b|\bwhile\b|\balthough\b|\bthough\b|\bhowever\b|\byet\b", _FLAGS
)
_SOFT_SPLIT = re.compile(r",|\band\b|\bor\b|\bnor\b|\bas\s+well\s+as\b", _FLAGS)
_LIST_LEAD = re.compile(
    rf"\s*(?:and\s+|or\s+|nor\s+)?(?:(?:in|into|within|of|to)\s+)?(?:the\s+)?"
    rf"(?:(?:{_SIDE}|bilateral|both|midline)\s+)?(?:{_MODIFIER}\s+){{0,2}}",
    _FLAGS,
)

# 4. Sides.
_SIDE_BEFORE = re.compile(
    r"(?:\b(?P<lr>left\s+and\s+right|right\s+and\s+left)|\b(?P<side>left|right)(?:[-\s]+sided)?|"
    r"\b(?P<bi>bilateral(?:ly)?|both)|\b(?P<mid>midline)|"
    r"\b(?P<bi2>bilaterally)\s+(?:in|within|involving|into)(?:\s+both)?)"
    r"(?:\s+(?:side|aspect|part|portion|half|hemisphere)\s+of)?"
    rf"\s+(?:the\s+)?(?:{_MODIFIER}[-\s]+){{0,3}}$",
    _FLAGS,
)
_SIDE_AFTER = re.compile(
    rf"^\s*(?:,\s*)?(?:{_TUMOR_NOUN}\s+)?(?:on\s+the\s+(?P<side>left|right)(?:\s+side)?\b|(?P<bi>bilaterally)\b|"
    r"on\s+both\s+sides\b)",
    _FLAGS,
)
_SIDE_ONLY = [
    (
        re.compile(
            rf"\b(left|right)(?:[-\s]+sided)?\s+(?:cerebral\s+)?(?:hemispheres?|hemispheric|half|side)\b|"
            r"\bon\s+the\s+(left|right)\b|\b(left|right)\s+of\s+(?:the\s+)?midline\b|"
            r"\b(left|right)[-\s]+sided\b|"
            rf"\b(left|right)\s+(?:[a-z-]+\s+){{0,3}}?{_TUMOR_NOUN}\b",
            _FLAGS,
        ),
        None,
    ),
    (
        re.compile(
            r"\bboth\s+(?:cerebral\s+)?hemispheres\b|\bon\s+both\s+sides\b|"
            r"\b(?:is|are)\s+bilateral\b|\bbilateral\s+hemispher\w*|"
            # v1.2 (D151): "bilateral involvement" with no region or lesion word.
            r"\bbilateral\s+(?:involvement|extension)\b|"
            rf"\bbilateral(?:ly)?\s+(?:[a-z-]+\s+){{0,2}}?{_TUMOR_NOUN}\b",
            _FLAGS,
        ),
        Hemisphere.BILATERAL,
    ),
    (
        re.compile(
            r"\b(?:in|at|along|across)\s+the\s+midline\b|\b(?:is|are|lies|lie)\s+(?:in\s+the\s+)?midline\b|"
            # v1.2 (D151): "on the midline" (not "on the midline structures": something pressed on)
            # and "midline location".
            r"\bon\s+the\s+midline\b(?!\s+(?:structures?|shift))|"
            r"\bmidline\s+(?:location|localization|position)\b|"
            rf"\bmidline\s+(?:[a-z-]+\s+){{0,2}}?{_TUMOR_NOUN}\b",
            _FLAGS,
        ),
        Hemisphere.MIDLINE,
    ),
]

# A region named only as something the tumor presses on is not where the tumor is.
_PRESSED_BEFORE = re.compile(
    r"(?:mass\s+effect\s+(?:up)?on|compression\s+of|effacement\s+of|displacement\s+of|"
    r"distortion\s+of|compress(?:es|ing)?|efface(?:s|ing)?|displac(?:es|ing)|distort(?:s|ing)?|"
    r"abut(?:s|ting)?|indent(?:s|ing)?|dilated|enlarged|prominent|trapped|effaced|compressed)"
    rf"\s+(?:the\s+)?(?:adjacent\s+)?(?:(?:{_SIDE}|both|bilateral)\s+)?(?:{_MODIFIER}\s+){{0,2}}$",
    _FLAGS,
)
_PRESSED_AFTER = re.compile(
    r"^\s*(?:is|are)\s+(?:mildly\s+|slightly\s+|markedly\s+|severely\s+)?(?:compressed|effaced|"
    r"displaced|dilated|enlarged|distorted|narrowed|prominent|trapped|entrapped|"
    r"of\s+normal\s+size|normal\s+in\s+size)\b",
    _FLAGS,
)
# Ventricles count only when the tumor is in them, never their size or hydrocephalus.
_VENTRICLE_STATE = re.compile(
    r"\b(?:hydroceph\w*|ventriculomegaly|dilat\w*|normal\s+(?:in\s+)?(?:size|caliber|calibre)|"
    r"effac\w*|compress\w*|mass\s+effect|asymmetr\w*|trapped|entrap\w*)\b",
    _FLAGS,
)

# 5. Polarity and certainty.
_HEDGE_PHRASES = (
    r"(?:cannot|can\s*not|can't|could\s+not|may\s+not|not)\s+(?:be\s+)?(?:excluded|ruled\s+out)"
)
_HEDGE = re.compile(
    rf"\b(?:{_HEDGE_PHRASES}|likely|unlikely|probably|probable|possible|possibly|may|might|could|"
    r"suspected|suspect|suspicious|suggests?|suggestive|suggesting|presumed|presumably|perhaps|"
    r"questionable|equivocal|concerning\s+for)\b",
    _FLAGS,
)
_NEGATION = re.compile(
    r"\b(?:no|not|without|spares?|spared|sparing|neither|nor|absent|never|free\s+of|rather\s+than|"
    r"unlikely)\b|n't\b",
    _FLAGS,
)
_HEDGE_PHRASE = re.compile(rf"\b{_HEDGE_PHRASES}\b", _FLAGS)
# Verbs before a region show that it is the object, not the subject, of its phrase.
_VERB = re.compile(
    r"\b(?:is|are|was|were|be|been|has|have|had|involves|involved|involving|extends|extended|"
    r"extending|arises|arising|occupies|occupying|seen|noted|identified|present|located|centred|"
    r"centered|lies|lying|measures|measuring|crosses|shows|demonstrates|contains|infiltrates|"
    r"invades|spreads|abuts|causes|reaches|enters)\b",
    _FLAGS,
)
_LIST_REST = re.compile(r"^(?:\s*(?:,|\band\b|\bor\b|\bnor\b)?\s*(?:the\s+)?§+)*", _FLAGS)
_NEGATED_PREDICATE = re.compile(
    r"^\s*(?:(?:is|are|was|were|remains?|appears?|seems?)\s+(?:both\s+)?(?:to\s+be\s+)?(?:also\s+)?"
    r"(?:not\s+(?:involved|affected|infiltrated|invaded)|uninvolved|unaffected|spared|normal|"
    r"unremarkable|intact|preserved|free\s+of\b|clear\b|"
    r"not\s+(?:seen|identified|present|demonstrated|evident|visible|noted))|(?:does|do)\s+not\s+appear\s+"
    r"(?:to\s+be\s+)?(?:involved|affected))",
    _FLAGS,
)
_HEDGED_PREDICATE = re.compile(
    r"^\s*(?:(?:is|are)\s+)?(?:both\s+)?(?:may|might|could|likely|probably|possibly|presumably)\s+"
    r"(?:both\s+)?(?:be\s+)?"
    r"(?:also\s+)?(?:involved|affected|infiltrated|invaded)",
    _FLAGS,
)
_HEDGED_ENDING = re.compile(
    rf"\b{_HEDGE_PHRASES}\b|\b(?:is|are|seems?|appears?)\s+(?:possible|probable|likely|suspected|"
    r"questionable)\b",
    _FLAGS,
)

_TUMOR_TYPE = _words("glioma", "glioblastoma", "meningioma", "pituitary", "adenoma")


@dataclass
class _Found:
    type: ClaimType
    start: int
    end: int
    region: Region | None = None
    side: Hemisphere | None = None
    value: float | None = None
    midline_structure: bool = False
    side_span: tuple[int, int] | None = None


def _blank(chars: list[str], start: int, end: int) -> None:
    for i in range(start, end):
        chars[i] = " "


def _side_of(match: re.Match[str]) -> Hemisphere:
    groups = match.groupdict()
    if groups.get("lr") or groups.get("bi") or groups.get("bi2"):
        return Hemisphere.BILATERAL
    if groups.get("mid"):
        return Hemisphere.MIDLINE
    return Hemisphere.LEFT if (groups.get("side") or "").lower() == "left" else Hemisphere.RIGHT


def _regions(text: str) -> list[_Found]:
    found: list[_Found] = []
    work = list(text)
    for match in _COMPOUND.finditer(text):
        end = match.end() + len(_TAIL.match(text, match.end()).group())  # type: ignore[union-attr]
        for part in _COMPOUND_PART.findall(match.group()):
            word = part.lower()
            region = REGION_PREFIXES.get(word) or _REGION_WORD[word]
            found.append(_Found(ClaimType.LOCATION, match.start(), end, region=region))
        _blank(work, match.start(), match.end())
    rest = "".join(work)
    for match in _REGION.finditer(rest):
        word = re.sub(r"\s+", " ", match.group().lower())
        end = match.end() + len(_TAIL.match(rest, match.end()).group())  # type: ignore[union-attr]
        found.append(
            _Found(
                ClaimType.LOCATION,
                match.start(),
                end,
                region=_REGION_WORD[word],
                midline_structure=bool(_MIDLINE_WORD.fullmatch(match.group())),
            )
        )
    found.sort(key=lambda f: f.start)
    return found


def _measurements(text: str) -> list[_Found]:
    found: list[_Found] = []
    work = list(text)
    for match in _VOLUME.finditer(text):
        found.append(_Found(ClaimType.VOLUME, match.start(), match.end(), value=float(match[1])))
        _blank(work, match.start(), match.end())
    for pattern in (_DIMENSIONS, _RANGE, _LENGTH):
        rest = "".join(work)
        for match in pattern.finditer(rest):
            if _NOT_SIZE_AFTER.match(rest, match.end()) or _NOT_SIZE_BEFORE.search(
                rest[: match.start()]
            ):
                continue
            numbers = [float(n) for n in match.groups()[:-1] if n is not None]
            factor = 10.0 if match.groups()[-1].lower().startswith("c") else 1.0
            value = round(max(numbers) * factor, 2)
            found.append(_Found(ClaimType.SIZE, match.start(), match.end(), value=value))
            _blank(work, match.start(), match.end())
    return found


def _segments(text: str, regions: list[_Found]) -> list[tuple[int, int]]:
    """Phrases as (start, end). A soft break is not a break when a list of regions goes on."""
    starts = {f.start for f in regions}
    cuts = [m.start() for m in _HARD_SPLIT.finditer(text)]
    for match in _SOFT_SPLIT.finditer(text):
        if re.search(r"\b(?:left|right)\s*$", text[: match.start()], _FLAGS) and re.match(
            r"\s*(?:left|right)\b", text[match.end() :], _FLAGS
        ):
            continue
        lead = _LIST_LEAD.match(text, match.end())
        after = match.end() + (len(lead.group()) if lead else 0)
        last_cut = max([0, *(c for c in cuts if c < match.start())])
        region_before = any(last_cut <= f.start < match.start() for f in regions)
        if after in starts and region_before:
            continue
        cuts.append(match.start())
    bounds = sorted({0, *cuts, len(text)})
    return list(pairwise(bounds))


def _segment_of(segments: list[tuple[int, int]], position: int) -> tuple[int, int]:
    for start, end in segments:
        if start <= position < end:
            return start, end
    return segments[-1]


# v1.1 (D136): "the frontal lobes are both involved", "the temporal lobes both show": "both" after
# a plural region means both sides. Not after a list ("the frontal and temporal lobes are both
# involved" means the two lobes, not two sides).
_PLURAL_REGION = re.compile(
    r"(?:lobes|hemispheres|cortices|convexities|gyri|poles|nuclei|thalami|hippocampi|ganglia|"
    r"insulae|opercula|regions)$",
    _FLAGS,
)
_BOTH_AFTER = re.compile(r"^\s*(?:(?:are|were|appear|seem|may|might|could)\s+)?both\b", _FLAGS)
_LIST_JOIN = re.compile(r"^\s*(?:,\s*)?(?:(?:and|or)\s+)?(?:the\s+)?$", _FLAGS)


def _both_after_plural(
    text: str, found: _Found, regions: list[_Found], seg_end: int
) -> re.Match[str] | None:
    if not _PLURAL_REGION.search(text[found.start : found.end]):
        return None
    if any(
        other.end <= found.start and _LIST_JOIN.match(text[other.end : found.start])
        for other in regions
        if other is not found
    ):
        return None
    return _BOTH_AFTER.match(text[found.end : seg_end])


def _attach_sides(text: str, regions: list[_Found], segments: list[tuple[int, int]]) -> None:
    for found in regions:
        seg_start, seg_end = _segment_of(segments, found.start)
        before = _SIDE_BEFORE.search(text[seg_start : found.start])
        after = _SIDE_AFTER.match(text[found.end : seg_end])
        side_match, offset = (before, seg_start) if before else (after, found.end)
        if side_match is None:
            both = _both_after_plural(text, found, regions, seg_end)
            if both is not None:
                found.side = Hemisphere.BILATERAL
                found.side_span = (found.end + both.start(), found.end + both.end())
                continue
            if found.region is Region.THALAMUS and re.search(
                r"thalami\b", text[found.start : found.end], _FLAGS
            ):
                found.side = Hemisphere.BILATERAL  # "the thalami": both
            continue
        side = _side_of(side_match)
        span = (offset + side_match.start(), offset + side_match.end())
        found.side_span = span
        if found.midline_structure and side is not Hemisphere.MIDLINE:
            continue  # "left pons": midline structures take only "midline"
        found.side = side
        if before:
            found.start = span[0]
        else:
            found.end = span[1]


def _drop_pressed(
    text: str, regions: list[_Found], segments: list[tuple[int, int]]
) -> list[_Found]:
    kept = []
    for found in regions:
        seg_start, seg_end = _segment_of(segments, found.start)
        if _PRESSED_BEFORE.search(text[seg_start : found.start]):
            continue
        if _PRESSED_AFTER.match(text[found.end : seg_end]):
            continue
        if found.region is Region.VENTRICLES and _VENTRICLE_STATE.search(text[seg_start:seg_end]):
            continue
        kept.append(found)
    return kept


def _merge(regions: list[_Found], segments: list[tuple[int, int]]) -> list[_Found]:
    """One claim per region and side in a phrase; a side-less mention gives way to a sided one."""
    out: list[_Found] = []
    for found in regions:
        segment = _segment_of(segments, found.start)
        same = [
            f for f in out if f.region is found.region and _segment_of(segments, f.start) == segment
        ]
        if any(f.side is found.side for f in same):
            twin = next(f for f in same if f.side is found.side)
            twin.end = max(twin.end, found.end) if found.start - twin.end <= 8 else twin.end
            continue
        if found.side is None and same:
            continue
        for f in same:
            if f.side is None:
                out.remove(f)
        out.append(found)
    return out


def _side_only(text: str, taken: list[_Found]) -> list[_Found]:
    work = list(text)
    for found in taken:
        _blank(work, found.start, found.end)
        if found.side_span:
            _blank(work, *found.side_span)
    rest = "".join(work)
    out = []
    for pattern, fixed in _SIDE_ONLY:
        for match in pattern.finditer(rest):
            if fixed is None:
                word = next(g for g in match.groups() if g)
                side = Hemisphere.LEFT if word.lower() == "left" else Hemisphere.RIGHT
            else:
                side = fixed
            out.append(_Found(ClaimType.LOCATION, match.start(), match.end(), side=side))
            _blank(work, match.start(), match.end())
        rest = "".join(work)
    return out


def _subject_position(before: str) -> bool:
    return not _VERB.search(before)


def _polarity_certainty(
    text: str, marked: str, found: _Found, segment: tuple[int, int]
) -> tuple[Polarity, Certainty]:
    before = text[segment[0] : found.start]
    after = marked[found.end : segment[1]]
    plain_after = text[found.end : segment[1]]
    negated = bool(_NEGATION.search(_HEDGE_PHRASE.sub(" ", before)))
    hedged = bool(_HEDGE.search(before))
    rest = after[len(_LIST_REST.match(after).group()) :]  # type: ignore[union-attr]
    # "... the left frontal lobe and the insula is not involved": a singular verb means the region
    # after the last "and" is the subject of its own clause, not one item of a list.
    own_clause = re.split(r",|\band\b|\bor\b|\bnor\b", before, flags=_FLAGS)[-1]
    singular = re.match(r"\s*(?:is|was|remains|appears|seems|does)\b", rest, _FLAGS)
    subject = _subject_position(before) or bool(singular and _subject_position(own_clause))
    if found.type is ClaimType.LOCATION and subject:
        if _NEGATED_PREDICATE.match(rest):
            negated = True
        if _HEDGED_PREDICATE.match(rest) or _HEDGED_ENDING.search(plain_after):
            hedged = True
        if re.search(r"\bunlikely\b", plain_after, _FLAGS):
            negated = hedged = True
    return (
        Polarity.NEGATED if negated else Polarity.AFFIRMED,
        Certainty.HEDGED if hedged else Certainty.DEFINITE,
    )


def extract(sentence: str) -> list[Claim]:
    """Every checkable claim in one sentence, in the order they appear."""
    return _extract(sentence, strict=False)


def names_location(sentence: str) -> bool:
    """Whether the sentence names a side or region in any way, also where `extract` finds nothing
    to check ("... cannot be determined", comparisons). For refusing a report that names a place
    when the place cannot be verified."""
    return any(c.type is ClaimType.LOCATION for c in _extract(sentence, strict=True))


# Any word that names a place, whatever its use: sides, hemispheres, lobes, every region word and
# the midline words.
_PLACE_WORD = re.compile(
    r"\b(?:left|right|bilateral(?:ly)?|midline|hemispher\w*|lobes?|lobar|"
    # D170: places around the brain the region list does not name (B6 c24)
    r"convexit(?:y|ies)|falx|falcine|tentori(?:um|al)|skull\s+base|sellar?|parasellar|"
    r"suprasellar|intrasellar|cavernous\s+sinus(?:es)?|cerebellopontine|olfactory\s+groove|"
    + _alternatives(
        {w.lower() for words in REGION_WORDS.values() for w in words}
        | {str(r) for r in Region}
        | {w.lower() for w in MIDLINE_WORDS}
    )
    + r")\b",
    re.IGNORECASE,
)


def names_place_word(sentence: str) -> bool:
    """For background sentences (D165), stricter than names_location: true when the extractor
    finds a location claim, or when any side, hemisphere, lobe or region word appears at all
    ("cerebral hemispheres", "a lobe", "often bilateral", "the frontal horn"). Background text is
    general knowledge about a tumor type, so it never needs a place word."""
    return names_location(sentence) or bool(_PLACE_WORD.search(sentence))


def _extract(sentence: str, *, strict: bool) -> list[Claim]:
    if _COMPARISON.search(sentence) and not strict:
        return []
    chars = list(sentence)
    for start, end in _midline_shifts(sentence):
        _blank(chars, start, end)
    for pattern in _NOT_CLAIMS:
        for match in pattern.finditer(sentence):
            _blank(chars, match.start(), match.end())
    text = "".join(chars)

    crossings = [
        _Found(ClaimType.MIDLINE_CROSSING, m.start(), m.end()) for m in _CROSSING.finditer(text)
    ]
    work = list(text)
    for found in crossings:
        _blank(work, found.start, found.end)
    text_no_crossing = "".join(work)

    regions = _regions(text_no_crossing)
    segments = _segments(text, regions)
    _attach_sides(text_no_crossing, regions, segments)
    all_regions = list(regions)  # dropped ones too: their side words are used up
    regions = _merge(_drop_pressed(text_no_crossing, regions, segments), segments)
    side_only = _side_only(text_no_crossing, all_regions)
    # A side-only claim adds nothing when a region claim already names that side.
    named_sides = {f.side for f in regions}
    side_only = [f for f in side_only if f.side not in named_sides]
    seen_sides: set[tuple[object, ...]] = set()
    unique_side_only = []
    for found in side_only:
        side_key = (found.side, _segment_of(segments, found.start))
        if side_key not in seen_sides:
            seen_sides.add(side_key)
            unique_side_only.append(found)
    # "A midline mass in the third ventricle": "midline" is the side of the midline structure.
    for found in list(unique_side_only):
        if found.side is not Hemisphere.MIDLINE:
            continue
        segment = _segment_of(segments, found.start)
        for region in regions:
            if (
                region.midline_structure
                and region.side is None
                and _segment_of(segments, region.start) == segment
            ):
                region.side = Hemisphere.MIDLINE
                unique_side_only.remove(found)
                break
    measurements = _measurements(text_no_crossing)

    marked_chars = list(text)
    for found in regions:
        for i in range(found.start, found.end):
            marked_chars[i] = "§"
    marked = "".join(marked_chars)

    claims = []
    said: set[tuple[object, ...]] = set()
    for found in sorted(
        [*crossings, *regions, *unique_side_only, *measurements], key=lambda f: f.start
    ):
        segment = _segment_of(segments, found.start)
        if _UNDETERMINED.search(text[segment[0] : segment[1]]) and not strict:
            continue
        polarity, certainty = _polarity_certainty(text, marked, found, segment)
        key = (found.type, found.side, found.region, found.value, polarity, certainty)
        if key in said:
            continue  # "the genu and body of the corpus callosum": one claim
        said.add(key)
        claims.append(
            Claim(
                type=found.type,
                side=found.side,
                region=found.region,
                value_ml=found.value if found.type is ClaimType.VOLUME else None,
                max_diameter_mm=found.value if found.type is ClaimType.SIZE else None,
                polarity=polarity,
                certainty=certainty,
                start=found.start,
                end=found.end,
            )
        )
    return claims


def names_tumor_type(sentence: str) -> bool:
    return bool(_TUMOR_TYPE.search(sentence))
