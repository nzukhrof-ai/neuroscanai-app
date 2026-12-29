"""The real report checker (CGVM): every claim in a report against the tumor mask (D143, D144).

It measures the mask on the SRI24 region map once (`mask_facts`, D140) and judges each claim the
extractor finds (app/reports/claims.py) against those facts. No LLM, no randomness: the same report
and mask always give the same statuses. Each claim keeps the numbers it was judged on
(`ClaimEvidence`), so a Verification page can show them later.

Same interface as the mock checker. Every new report is checked by this one (D197).
"""

from __future__ import annotations

import zlib
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal

import nibabel as nib
import numpy as np
import numpy.typing as npt

from app.cgvm.atlas import Atlas, load_atlas
from app.cgvm.mask_facts import (
    Crossing,
    EmptyMaskError,
    Evidence,
    GridError,
    Involvement,
    MaskFacts,
    RegionFacts,
    Scheme,
    SideFacts,
    TumorPart,
    hemisphere_zone,
    mask_facts,
    outline_facts,
)
from app.cgvm.orientation import Affine, has_orientation
from app.cgvm.placement import placed_facts
from app.cgvm.thresholds import THRESHOLDS, Thresholds
from app.inference.contract import FactsCard, Hemisphere, Region
from app.models import InputType
from app.reports import claims
from app.reports.contract import (
    MAX_SENTENCE,
    Checks,
    Claim,
    ClaimCheck,
    ClaimEvidence,
    ClaimType,
    Polarity,
    RegionEvidence,
    Report,
    SentenceCheck,
    SentenceStatus,
    SideEvidence,
)
from app.reports.interfaces import MaskFile, ReportChecker, as_checks
from app.reports.mock import NO_CLAIM, NO_TUMOR, TYPE_UNCHECKED

VERIFIED = SentenceStatus.VERIFIED
CONTRADICTED = SentenceStatus.CONTRADICTED
CANNOT = SentenceStatus.CANNOT_VERIFY
_WORST_FIRST = (CONTRADICTED, CANNOT, VERIFIED)

# A decompressed mask larger than this is refused (a 500 MB upload gives a smaller uint8 mask).
MAX_MASK_BYTES = 256 * 1024 * 1024

NO_MASK = "No tumor outline is stored, so there is nothing to compare this sentence with."
IMAGE_2D = "A single 2D image has no known orientation."
IMAGE_2D_MEASURE = "A volume or size cannot be measured on a single 2D image."
UNREADABLE = "The tumor outline could not be read, so this sentence cannot be checked."
NOT_ON_ATLAS = (
    "The tumor outline is not in the atlas space (SRI24), so it cannot be measured against "
    "brain regions."
)
ALIGNED = "The scan was aligned to the brain atlas; a position error of up to {mm:g} mm is allowed."
ALIGNED_SELLA = (
    "The scan was aligned to an atlas of the head round the sella; a position error of up to "
    "{mm:g} mm is allowed."
)
NO_T2 = (
    "The scan has no usable T2, so the tumor outline may be in the wrong place and no side or "
    "region is checked against it."
)
NO_ORIENTATION = (
    "The scan does not record its orientation, so side, region and midline crossing cannot be "
    "checked."
)
NEGATED_MEASURE = "This sentence says what a measurement is not, which is not checked."

SideName = Literal["left", "right"]
ZoneName = Literal["involved", "not_involved", "uncertain"]
_ZONE_NAMES: dict[Involvement, ZoneName] = {
    Involvement.INVOLVED: "involved",
    Involvement.NOT_INVOLVED: "not_involved",
    Involvement.UNCERTAIN: "uncertain",
}
_ZONE_STATUS = {
    Involvement.INVOLVED: VERIFIED,
    Involvement.NOT_INVOLVED: CONTRADICTED,
    Involvement.UNCERTAIN: CANNOT,
}
_ZONE_WORDS = {
    Involvement.INVOLVED: "involved",
    Involvement.NOT_INVOLVED: "not involved",
    Involvement.UNCERTAIN: "uncertain",
}
_SIDE_WORDS = {
    Hemisphere.LEFT: "left",
    Hemisphere.RIGHT: "right",
    Hemisphere.BILATERAL: "both sides",
    Hemisphere.MIDLINE: "midline",
    Hemisphere.CANNOT_VERIFY: "cannot be decided",
}
# Rule 2 (D144): an affirmed side alone against the side fact. Missing pairs: cannot verify.
_SIDE_TABLE: dict[tuple[Hemisphere, Hemisphere], SentenceStatus] = {
    (Hemisphere.LEFT, Hemisphere.LEFT): VERIFIED,
    (Hemisphere.LEFT, Hemisphere.RIGHT): CONTRADICTED,
    (Hemisphere.LEFT, Hemisphere.BILATERAL): CONTRADICTED,
    (Hemisphere.RIGHT, Hemisphere.RIGHT): VERIFIED,
    (Hemisphere.RIGHT, Hemisphere.LEFT): CONTRADICTED,
    (Hemisphere.RIGHT, Hemisphere.BILATERAL): CONTRADICTED,
    (Hemisphere.BILATERAL, Hemisphere.BILATERAL): VERIFIED,
    (Hemisphere.BILATERAL, Hemisphere.LEFT): CONTRADICTED,
    (Hemisphere.BILATERAL, Hemisphere.RIGHT): CONTRADICTED,
    (Hemisphere.MIDLINE, Hemisphere.MIDLINE): VERIFIED,
    (Hemisphere.MIDLINE, Hemisphere.LEFT): CONTRADICTED,
    (Hemisphere.MIDLINE, Hemisphere.RIGHT): CONTRADICTED,
}


class MaskReadError(ValueError):
    """The stored mask is not a readable NIfTI label map."""


@dataclass(frozen=True)
class Judged:
    status: SentenceStatus
    evidence: ClaimEvidence

    @property
    def text(self) -> str:
        return self.evidence.note


def read_mask(data: bytes) -> tuple[npt.NDArray[np.integer], Affine, bool]:
    """The label map, its affine, and whether its header records an orientation."""
    try:
        raw = data
        if data[:2] == b"\x1f\x8b":
            unpack = zlib.decompressobj(16 + zlib.MAX_WBITS)
            raw = unpack.decompress(data, MAX_MASK_BYTES)
            if unpack.unconsumed_tail or not unpack.eof:
                raise MaskReadError("the mask is too large or cut off")
        image = nib.Nifti1Image.from_bytes(raw)
        voxels = np.asarray(image.dataobj)
        affine = np.asarray(image.affine, dtype=np.float64)
        known = has_orientation(image.header)
    except MaskReadError:
        raise
    except Exception as exc:  # nibabel and zlib raise many kinds of errors on damaged files
        raise MaskReadError("the mask is not a readable NIfTI file") from exc
    if not np.issubdtype(voxels.dtype, np.integer):
        if not np.all(np.isfinite(voxels)) or not np.array_equal(voxels, np.round(voxels)):
            raise MaskReadError("the mask holds values that are not labels")
        voxels = voxels.astype(np.int16)
    return voxels, affine, known


# ------------------------------------------------------------------------- formatting


def _pct(fraction: float) -> str:
    return f"{fraction * 100:.1f}%"


def _ml(value: float) -> str:
    return f"{value:.1f} mL"


def _mm(value: float) -> str:
    return f"{value:.1f} mm"


def _base(facts: MaskFacts) -> dict[str, object]:
    """What every claim's evidence says about the measurement itself."""
    return {
        "measured_part": facts.part.value,
        "part_note": facts.part_note,
        "orientation_known": facts.orientation_known,
        "outside_atlas_fraction": facts.outside_atlas_fraction,
        "filled_fraction": facts.filled_fraction,
    }


def _evidence(facts: MaskFacts, note: str, **fields: object) -> ClaimEvidence:
    return ClaimEvidence.model_validate({**_base(facts), "note": note, **fields})


def _region_evidence(
    region: Region, side: SideName | None, ev: Evidence, t: Thresholds
) -> RegionEvidence:
    return RegionEvidence(
        region=region,
        side=side,
        zone=_ZONE_NAMES[ev.status],
        fraction=ev.fraction,
        volume_ml=ev.volume_ml,
        filled_fraction=ev.filled_fraction,
        distance_mm=ev.distance_mm,
        farther_than_mm=t.distance_search_mm if ev.distance_mm is None else None,
    )


def _region_text(region: Region, side: SideName | None, ev: Evidence, t: Thresholds) -> str:
    name = f"{side.capitalize()} {region.value}" if side else region.value.capitalize()
    text = f"{name}: {_pct(ev.fraction)} of the tumor ({_ml(ev.volume_ml)}), "
    text += _ZONE_WORDS[ev.status]
    if ev.status is not Involvement.INVOLVED and ev.fraction < 1:
        if ev.distance_mm is None:
            text += f", the rest more than {t.distance_search_mm:g} mm away"
        else:
            text += f", the rest {_mm(ev.distance_mm)} away"
    return text + "."


def _sides(facts: MaskFacts) -> SideFacts:
    if facts.side_facts is None:
        raise ValueError("side facts exist only when the orientation is known")
    return facts.side_facts


def _side_evidence(facts: MaskFacts, named_zone: Involvement | None = None) -> SideEvidence:
    sf = _sides(facts)
    return SideEvidence(
        side=facts.side,
        left_fraction=sf.left_fraction,
        right_fraction=sf.right_fraction,
        left_ml=sf.left_ml,
        right_ml=sf.right_ml,
        midline_structure_fraction=sf.midline_structure_fraction,
        distance_to_plane_mm=sf.distance_to_plane_mm,
        named_zone=_ZONE_NAMES[named_zone] if named_zone is not None else None,
    )


def _side_text(facts: MaskFacts) -> str:
    sf = _sides(facts)
    return (
        f"Tumor outline: {_pct(sf.left_fraction)} left ({_ml(sf.left_ml)}), "
        f"{_pct(sf.right_fraction)} right ({_ml(sf.right_ml)}), "
        f"{_pct(sf.midline_structure_fraction)} in midline structures; "
        f"side: {_SIDE_WORDS[facts.side]}."
    )


# ------------------------------------------------------------------------- judging


def _flip(status: SentenceStatus) -> SentenceStatus:
    """A negated claim: what verifies the affirmed claim contradicts it, and back."""
    return {VERIFIED: CONTRADICTED, CONTRADICTED: VERIFIED}.get(status, status)


def _judge_region(claim: Claim, region: Region, facts: MaskFacts, t: Thresholds) -> Judged:
    rf: RegionFacts = next(r for r in facts.regions if r.region is region)
    negated = claim.polarity is Polarity.NEGATED
    if claim.side is Hemisphere.BILATERAL:
        both: list[tuple[SideName, Evidence]] = [("left", rf.left), ("right", rf.right)]
        zones = {ev.status for _, ev in both}
        # Rule 1 (D144): both involved verifies; either side not involved contradicts.
        if Involvement.NOT_INVOLVED in zones:
            status = VERIFIED if negated else CONTRADICTED
        elif zones == {Involvement.INVOLVED}:
            status = CONTRADICTED if negated else VERIFIED
        else:
            status = CANNOT
        note = " ".join(_region_text(rf.region, s, ev, t) for s, ev in both)
        return Judged(
            status,
            _evidence(
                facts, note, regions=[_region_evidence(rf.region, s, ev, t) for s, ev in both]
            ),
        )
    side: SideName | None = None
    ev = rf.overall
    if claim.side is Hemisphere.LEFT:
        side, ev = "left", rf.left
    elif claim.side is Hemisphere.RIGHT:
        side, ev = "right", rf.right
    status = _ZONE_STATUS[ev.status]
    return Judged(
        _flip(status) if negated else status,
        _evidence(
            facts,
            _region_text(rf.region, side, ev, t),
            regions=[_region_evidence(rf.region, side, ev, t)],
        ),
    )


def _named_hemisphere_zone(side: Hemisphere, facts: MaskFacts, t: Thresholds) -> Involvement:
    """Rule 3 (D144). For an aligned scan: the zone that holds at every allowed position."""
    if facts.side_zones is not None:
        return facts.side_zones[0 if side is Hemisphere.LEFT else 1]
    return hemisphere_zone(side, _sides(facts), t)


def _judge_side(claim: Claim, side: Hemisphere, facts: MaskFacts, t: Thresholds) -> Judged:
    if claim.polarity is Polarity.NEGATED and side in (Hemisphere.LEFT, Hemisphere.RIGHT):
        zone = _named_hemisphere_zone(side, facts, t)
        status = _flip(_ZONE_STATUS[zone])
        note = f"{_side_text(facts)} The {side.value} side is {_ZONE_WORDS[zone]}."
        return Judged(status, _evidence(facts, note, sides=_side_evidence(facts, zone)))
    status = _SIDE_TABLE.get((side, facts.side), CANNOT)
    if claim.polarity is Polarity.NEGATED:
        # "Not bilateral", "not in the midline": the table read the other way.
        status = _flip(status)
    return Judged(status, _evidence(facts, _side_text(facts), sides=_side_evidence(facts)))


def _judge_volume(claim: Claim, facts: MaskFacts, t: Thresholds) -> Judged:
    """Against the volume the report states: the core, however small (D198)."""
    measured = facts.stated_volume_ml
    if facts.core_volume_ml is not None and facts.part is TumorPart.WHOLE_TUMOR:
        # The evidence must name the part that this number belongs to.
        facts = replace(facts, part=TumorPart.TUMOR_CORE, part_note=None)
    if claim.polarity is Polarity.NEGATED or claim.value_ml is None:
        return Judged(CANNOT, _evidence(facts, NEGATED_MEASURE, measured_ml=measured))
    allowed = max(t.volume_claim_tolerance_fraction * measured, t.volume_claim_tolerance_ml)
    low, high = max(0.0, measured - allowed), measured + allowed
    close = low - 1e-9 <= claim.value_ml <= high + 1e-9
    note = f"The tumor outline measures {_ml(measured)}; accepted {_ml(low)} to {_ml(high)}."
    return Judged(
        VERIFIED if close else CONTRADICTED,
        _evidence(facts, note, measured_ml=measured, accepted_min_ml=low, accepted_max_ml=high),
    )


def _judge_size(claim: Claim, facts: MaskFacts, t: Thresholds) -> Judged:
    three_d = facts.largest_diameter_3d_mm
    axial = facts.largest_axial_diameter_mm
    if claim.polarity is Polarity.NEGATED or claim.max_diameter_mm is None:
        return Judged(
            CANNOT,
            _evidence(facts, NEGATED_MEASURE, diameter_3d_mm=three_d, axial_diameter_mm=axial),
        )
    tol = t.size_claim_tolerance_mm
    high = three_d + tol
    if axial is None:
        # Rule 5 (D144): no slice is longer than the 3D diameter; no lower bound without axial.
        above = claim.max_diameter_mm > high + 1e-9
        note = (
            f"Largest 3D diameter: {_mm(three_d)}; no axial diameter, because the slice direction "
            f"is not known; at most {_mm(high)} can be right."
        )
        return Judged(
            CONTRADICTED if above else CANNOT,
            _evidence(facts, note, diameter_3d_mm=three_d, accepted_max_mm=high),
        )
    low = max(0.0, axial - tol)
    inside = low - 1e-9 <= claim.max_diameter_mm <= high + 1e-9
    note = (
        f"Largest diameter: {_mm(axial)} in one axial slice, {_mm(three_d)} in 3D; "
        f"accepted {_mm(low)} to {_mm(high)}."
    )
    return Judged(
        VERIFIED if inside else CONTRADICTED,
        _evidence(
            facts,
            note,
            axial_diameter_mm=axial,
            diameter_3d_mm=three_d,
            accepted_min_mm=low,
            accepted_max_mm=high,
        ),
    )


def _judge_crossing(claim: Claim, facts: MaskFacts) -> Judged:
    status = {Crossing.YES: VERIFIED, Crossing.NO: CONTRADICTED}.get(facts.midline_crossing, CANNOT)
    if claim.polarity is Polarity.NEGATED:
        status = _flip(status)
    note = f"{_side_text(facts)} Midline crossing: {facts.midline_crossing.value}."
    return Judged(
        status,
        _evidence(
            facts,
            note,
            sides=_side_evidence(facts),
            midline_crossing=facts.midline_crossing.value,
        ),
    )


def judge(
    claim: Claim, facts: MaskFacts, t: Thresholds = THRESHOLDS, *, t2_unusable: bool = False
) -> Judged:
    """One claim against the mask facts. Hedged claims are judged like definite ones (D133)."""
    if claim.type is ClaimType.VOLUME:
        return _judge_volume(claim, facts, t)
    if claim.type is ClaimType.SIZE:
        return _judge_size(claim, facts, t)
    if t2_unusable:
        return Judged(CANNOT, _evidence(facts, NO_T2))
    if not facts.orientation_known:
        return Judged(CANNOT, _evidence(facts, NO_ORIENTATION))
    if not facts.on_atlas:
        return Judged(CANNOT, _evidence(facts, NOT_ON_ATLAS))
    return _allow_for_position(_judge_place(claim, facts, t), claim, facts)


def _allow_for_position(judged: Judged, claim: Claim, facts: MaskFacts) -> Judged:
    """The evidence of an aligned scan says how exact its position is (D240, D242)."""
    if facts.position_error_mm is None:
        return judged
    by_sella = facts.sella_error_mm is not None and claim.region in (None, Region.SELLAR_REGION)
    allowed = (
        ALIGNED_SELLA.format(mm=facts.sella_error_mm)
        if by_sella
        else ALIGNED.format(mm=facts.position_error_mm)
    )
    note = f"{judged.text} {allowed}"
    if len(note) > MAX_SENTENCE:
        return judged
    return Judged(judged.status, judged.evidence.model_copy(update={"note": note}))


def _judge_place(claim: Claim, facts: MaskFacts, t: Thresholds) -> Judged:
    if claim.type is ClaimType.MIDLINE_CROSSING:
        return _judge_crossing(claim, facts)
    if claim.region is not None:
        return _judge_region(claim, claim.region, facts, t)
    if claim.side is not None:
        return _judge_side(claim, claim.side, facts, t)
    raise ValueError("a location claim names a side or a region")


def _unmeasured(claim: Claim, reason: str) -> str:
    """On a 2D image a volume or size fails for another reason than a side."""
    if reason == IMAGE_2D and claim.type in (ClaimType.VOLUME, ClaimType.SIZE):
        return IMAGE_2D_MEASURE
    return reason


def _fit(texts: list[str]) -> str:
    """Join the evidence texts, leaving out whole ones that would not fit in one field."""
    kept: list[str] = []
    for text in dict.fromkeys(texts):
        if len(" ".join([*kept, text])) <= MAX_SENTENCE:
            kept.append(text)
    return " ".join(kept) if kept else texts[0][: MAX_SENTENCE - 3] + "..."


class CgvmReportChecker(ReportChecker):
    name = "cgvm-1"
    is_mock = False

    def __init__(
        self,
        atlas: Atlas | None = None,
        thresholds: Thresholds = THRESHOLDS,
        scheme: Scheme = Scheme.BINARY,
    ) -> None:
        """scheme: how the stored mask is labelled. BINARY for the app's 0/1 masks (D72); the
        evaluation passes the ground truth's scheme so the tumor core is measured (D146)."""
        self._atlas = atlas
        self._t = thresholds
        self._scheme = scheme

    def measure(self, mask: MaskFile) -> MaskFacts:
        """Raises ValueError (MaskReadError, EmptyMaskError or a label outside the scheme) when the
        mask cannot be measured. A scan that was aligned to the atlas: its stored placement is used
        (D240). A misplaced scan without one, or off the atlas grid: volume and diameters only
        (D199)."""
        voxels, affine, known = read_mask(mask.read())
        # Masks of 0 and 1 (D72): the whole tumor is measured (D145), or the scheme the checker
        # was made with (the evaluation's ground truth). The real 3D models' masks hold tumor core
        # and edema: the core is measured, as for the facts card (D178).
        scheme = self._scheme if mask.labels == "binary" else Scheme(mask.labels)
        if known and mask.placement is not None:
            atlas = self._atlas if self._atlas is not None else load_atlas()
            return placed_facts(
                voxels, affine, scheme, mask.placement, atlas=atlas, thresholds=self._t
            )
        if known and mask.misplaced:
            return outline_facts(voxels, affine, scheme, thresholds=self._t)
        try:
            return mask_facts(
                voxels,
                affine,
                scheme,
                orientation_known=known,
                atlas=self._atlas if self._atlas is not None or not known else load_atlas(),
                thresholds=self._t,
            )
        except GridError:
            return outline_facts(voxels, affine, scheme, thresholds=self._t)

    def check_sentences(
        self, sentences: Sequence[str], facts: FactsCard, mask: MaskFile | None
    ) -> list[SentenceCheck]:
        reason: str | None = None
        measured: MaskFacts | None = None
        if not facts.tumor_present:
            reason = NO_TUMOR
        elif facts.input_type is InputType.IMAGE_2D:
            reason = IMAGE_2D
        elif mask is None:
            reason = NO_MASK
        else:
            try:
                measured = self.measure(mask)
            except MaskReadError:
                reason = UNREADABLE
            except EmptyMaskError:
                reason = NO_MASK
            except ValueError:
                reason = UNREADABLE
        t2_unusable = mask is not None and mask.t2_unusable
        return [self._check(s, measured, reason, t2_unusable) for s in sentences]

    def check_measured(self, report: Report, measured: MaskFacts) -> Checks:
        """Check a report against facts already measured (the evaluation measures each case once
        and judges it under several threshold settings, D146)."""
        return as_checks(
            report, [self._check(s, measured, None, False) for s in report.sentences()]
        )

    def _check(
        self,
        sentence: str,
        measured: MaskFacts | None,
        reason: str | None,
        t2_unusable: bool,
    ) -> SentenceCheck:
        found = claims.extract(sentence)
        if not found:
            return SentenceCheck(status=SentenceStatus.NO_LOCATION_CLAIM, evidence=NO_CLAIM)
        if measured is None:
            judged = [
                Judged(CANNOT, ClaimEvidence(note=_unmeasured(claim, reason or NO_MASK)))
                for claim in found
            ]
        else:
            judged = [judge(claim, measured, self._t, t2_unusable=t2_unusable) for claim in found]
        status = next(s for s in _WORST_FIRST if any(j.status is s for j in judged))
        if status is CONTRADICTED:
            texts = [j.text for j in judged if j.status is status]
        else:
            texts = [j.text for s in _WORST_FIRST[1:] for j in judged if j.status is s]
            if status is VERIFIED and claims.names_tumor_type(sentence):
                texts.append(TYPE_UNCHECKED)
        return SentenceCheck(
            status=status,
            evidence=_fit(texts),
            claims=[
                ClaimCheck(**claim.model_dump(), status=j.status, evidence=j.evidence)
                for claim, j in zip(found, judged, strict=True)
            ],
        )
