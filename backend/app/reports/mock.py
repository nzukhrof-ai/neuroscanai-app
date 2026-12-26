"""The mock writer and the mock checker, for tests. The writer's sentences, without its deliberate
mistakes, are also the fixed report when the language model is not available.

The writer fills fixed sentences from the facts card. A writer that is always right would never
show "Contradicted", so in about 1 in 4 scans with a left or right side it names the wrong side on
purpose, always for the same results, and says so (`test_fault`, D109).

The checker really compares the claims in each sentence with the facts card; it is never told about
the fault. It takes the mask like the real one will, but does not open it.
"""

import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass

from app.inference.contract import FactsCard, Hemisphere, TumorLabel
from app.models import InputType
from app.reports import claims
from app.reports.contract import (
    Claim,
    ClaimCheck,
    ClaimType,
    Polarity,
    Report,
    SentenceCheck,
    SentenceStatus,
)
from app.reports.interfaces import MaskFile, ReportChecker, ReportWriter, WrittenReport

FAULT_ONE_IN = 4
_OPPOSITE = {Hemisphere.LEFT: Hemisphere.RIGHT, Hemisphere.RIGHT: Hemisphere.LEFT}
_PLACES = {
    Hemisphere.LEFT: "in the left hemisphere",
    Hemisphere.RIGHT: "in the right hemisphere",
    Hemisphere.BILATERAL: "in both hemispheres",
    Hemisphere.MIDLINE: "in the midline",
}
_TYPES = {
    TumorLabel.GLIOMA: "a glioma",
    TumorLabel.MENINGIOMA: "a meningioma",
    TumorLabel.PITUITARY: "a pituitary tumor",
}
SPECIALIST = "Review by a qualified specialist is required."
OUTLINED = "A tumor is outlined in the scan."
# Results from before 2D outlines existed (D155, D185).
NO_OUTLINE_2D = "A tumor is detected; no outline is available for a single 2D image."
UNCERTAIN = "The result is uncertain."
# A tumor that is suspected but could not be outlined (D186). Every writer uses exactly these, so no
# language model can name a type for it.
SUSPECTED_FINDINGS = (
    "A tumor is suspected, but it could not be outlined in this image.",
    "The side and region of the tumor cannot be verified for this scan.",
    "The volume cannot be measured on a 2D image.",
)
SUSPECTED_IMPRESSION = "A tumor is suspected; its type cannot be determined from this image."

# The two checks of a 2D image disagree (D187, D191). Fixed for every writer: neither a type as the
# finding nor a confidence may be written about it. The impression is the page's headline.
DISAGREE_FINDING = "An area is outlined, but the check of the whole image found no tumor."
DISAGREE_IMPRESSION = (
    "Checks disagree: possible abnormal area.",
    "Specialist review required.",
)


def disagree_report(facts: FactsCard, model: str) -> Report:
    if facts.tumor_type is None:
        raise ValueError("no result to write about")
    return Report(
        findings=[
            DISAGREE_FINDING,
            f"Outline resembles: {facts.tumor_type.label.value}.",
            "The side and region of the outlined area cannot be verified for this scan.",
            "The volume cannot be measured on a 2D image.",
        ],
        impression=[*DISAGREE_IMPRESSION],
        sources=[],
        model=model,
    )


def _has_fault(facts: FactsCard) -> bool:
    if facts.hemisphere not in _OPPOSITE:
        return False
    # Without the mask's random id, so the same result always gives the same report.
    content = facts.model_dump_json(exclude={"mask_file"})
    return hashlib.sha256(content.encode("utf-8")).digest()[0] % FAULT_ONE_IN == 0


def _percent(confidence: float) -> int:
    """Rounded down, like the results page: 69.9 % must not read as 70 %."""
    return math.floor(confidence * 100 + 1e-6)


def _listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _volume(volume_ml: float) -> str:
    return "less than 0.1 ml" if volume_ml < 0.1 else f"{volume_ml:.1f} ml"


class MockReportWriter(ReportWriter):
    name = "mock-report-1"
    is_mock = True

    def __init__(self, *, deliberate_faults: bool = True) -> None:
        # Off when it stands in for the LLM writer: a fallback never has the mistake (D163).
        self.deliberate_faults = deliberate_faults

    def write(self, facts: FactsCard) -> WrittenReport:
        kind = facts.tumor_type
        if kind is None:
            raise ValueError("no result to write about")
        if kind.confidence is None:  # exactly for "cannot determine" (D186)
            return self._report(
                [*SUSPECTED_FINDINGS], [SUSPECTED_IMPRESSION, UNCERTAIN, SPECIALIST]
            )
        confidence = f"model confidence {_percent(kind.confidence)}%"
        closing = [UNCERTAIN, SPECIALIST] if kind.uncertain else [SPECIALIST]
        if not facts.tumor_present:
            return self._report(
                [f"No tumor was found ({confidence})."], ["No tumor was found.", *closing]
            )

        fault = self.deliberate_faults and _has_fault(facts)
        findings, impression = [], [f"The result suggests {_TYPES[kind.label]}."]
        side = facts.hemisphere
        if side is None or side is Hemisphere.CANNOT_VERIFY:
            findings += [
                OUTLINED if facts.mask_file is not None else NO_OUTLINE_2D,
                "The side and region of the tumor cannot be verified for this scan.",
            ]
        else:
            named = _OPPOSITE[side] if fault else side
            findings.append(f"A tumor is outlined {_PLACES[named]}.")
            impression.append(f"The tumor is {_PLACES[side]}.")
        if facts.regions:
            findings.append(f"It involves the {_listed([r.value for r in facts.regions])}.")
        if facts.volume_ml is not None:
            # The tumor core volume (D171, D178), so it is not taken for the whole lesion.
            findings.append(f"The tumor core volume is {_volume(facts.volume_ml)}.")
        elif facts.input_type is InputType.IMAGE_2D:
            findings.append("The volume cannot be measured on a 2D image.")
        findings.append(f"The appearance suggests {_TYPES[kind.label]} ({confidence}).")
        return self._report(findings, [*impression, *closing], fault=fault)

    def _report(
        self, findings: list[str], impression: list[str], *, fault: bool = False
    ) -> WrittenReport:
        return WrittenReport(
            Report(findings=findings, impression=impression, sources=[], model=self.name), fault
        )


_SIDE_NAMES = {
    Hemisphere.LEFT: "left hemisphere",
    Hemisphere.RIGHT: "right hemisphere",
    Hemisphere.BILATERAL: "both hemispheres",
    Hemisphere.MIDLINE: "midline",
}
NO_TUMOR = "No tumor was outlined, so there is nothing to compare this sentence with."
NO_CLAIM = "This sentence names no side, region, volume, size or midline crossing."
NO_LOCATION = "The location cannot be verified for this scan."
NO_REGION = "No region was reported for this tumor."
NO_VOLUME = "The volume cannot be measured for this scan."
NO_SIZE = "The tumor outline gives no diameter to compare with."
NO_CROSSING = "The tumor outline does not say whether the tumor crosses the midline."
NEGATED = "This sentence says what is absent, which the tumor outline cannot confirm."
TYPE_UNCHECKED = "The tumor outline shows where the tumor is, not which type it is."
_WORST_FIRST = (SentenceStatus.CONTRADICTED, SentenceStatus.CANNOT_VERIFY, SentenceStatus.VERIFIED)


@dataclass
class _Judged:
    status: SentenceStatus
    texts: list[str]


class MockReportChecker(ReportChecker):
    """Checks every claim the extractor finds (app/reports/claims.py) against the facts card.

    A hedged claim is checked like a definite one: a possibly wrong side is still wrong (D133). A
    negated claim is contradicted when the card shows exactly what it denies, and cannot be verified
    otherwise, because the outline cannot prove that something is absent. Size and midline crossing
    are not on the card, so they cannot be verified here; the real checker can measure them on the
    mask.
    """

    name = "mock-check-1"
    is_mock = True

    def check_sentences(
        self, sentences: Sequence[str], facts: FactsCard, mask: MaskFile | None
    ) -> list[SentenceCheck]:
        return [self._check(sentence, facts) for sentence in sentences]

    def _check(self, sentence: str, facts: FactsCard) -> SentenceCheck:
        """The worst of its claims decides (D115)."""
        found = claims.extract(sentence)
        if not found:
            return SentenceCheck(status=SentenceStatus.NO_LOCATION_CLAIM, evidence=NO_CLAIM)
        judged = [self._judge(claim, facts) for claim in found]
        status = next(s for s in _WORST_FIRST if any(j.status is s for j in judged))
        if status is SentenceStatus.CONTRADICTED:
            texts = [t for j in judged if j.status is status for t in j.texts]
        else:
            # What could not be checked first, then what matched.
            texts = [t for s in _WORST_FIRST[1:] for j in judged if j.status is s for t in j.texts]
            if status is SentenceStatus.VERIFIED and claims.names_tumor_type(sentence):
                texts.append(TYPE_UNCHECKED)
        return SentenceCheck(
            status=status,
            evidence=" ".join(dict.fromkeys(texts)),
            claims=[
                ClaimCheck(**claim.model_dump(), status=j.status)
                for claim, j in zip(found, judged, strict=True)
            ],
        )

    def _judge(self, claim: Claim, facts: FactsCard) -> _Judged:
        cannot = SentenceStatus.CANNOT_VERIFY
        if not facts.tumor_present:
            return _Judged(cannot, [NO_TUMOR])
        if claim.type is ClaimType.SIZE:
            return _Judged(cannot, [NO_SIZE])
        if claim.type is ClaimType.MIDLINE_CROSSING:
            return _Judged(cannot, [NO_CROSSING])
        if claim.type is ClaimType.VOLUME:
            return self._judge_volume(claim, facts)
        return self._judge_location(claim, facts)

    def _judge_volume(self, claim: Claim, facts: FactsCard) -> _Judged:
        if facts.volume_ml is None:
            return _Judged(SentenceStatus.CANNOT_VERIFY, [NO_VOLUME])
        if claim.polarity is Polarity.NEGATED or claim.value_ml is None:
            return _Judged(SentenceStatus.CANNOT_VERIFY, [NEGATED])
        allowed = max(0.1, 0.05 * facts.volume_ml) + 1e-9
        text = f"The tumor outline measures {_volume(facts.volume_ml)}."
        close = abs(claim.value_ml - facts.volume_ml) <= allowed
        return _Judged(SentenceStatus.VERIFIED if close else SentenceStatus.CONTRADICTED, [text])

    def _judge_location(self, claim: Claim, facts: FactsCard) -> _Judged:
        hemisphere = facts.hemisphere
        if hemisphere is None or hemisphere is Hemisphere.CANNOT_VERIFY:
            return _Judged(SentenceStatus.CANNOT_VERIFY, [NO_LOCATION])
        unknown: list[str] = []
        right: list[str] = []
        wrong: list[str] = []
        if claim.side is not None:
            text = f"The tumor outline is in: {_SIDE_NAMES[hemisphere]}."
            (right if claim.side is hemisphere else wrong).append(text)
        if claim.region is not None:
            if not facts.regions:
                unknown.append(NO_REGION)
            else:
                text = f"Regions of the tumor outline: {_listed(list(facts.regions))}."
                (right if claim.region in facts.regions else wrong).append(text)

        if claim.polarity is Polarity.NEGATED:
            # Contradicted only when the card shows exactly what the sentence denies.
            if right and not wrong and not unknown:
                return _Judged(SentenceStatus.CONTRADICTED, right)
            return _Judged(SentenceStatus.CANNOT_VERIFY, [NEGATED, *unknown])
        if wrong:
            return _Judged(SentenceStatus.CONTRADICTED, wrong)
        if unknown:
            return _Judged(SentenceStatus.CANNOT_VERIFY, [*unknown, *right])
        return _Judged(SentenceStatus.VERIFIED, right)
