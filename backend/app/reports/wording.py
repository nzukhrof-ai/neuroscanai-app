"""The words for a checked sentence: one place for the page and the PDF (D201, D202).

The label names what was compared: a place is "verified" or "contradicted", a volume or size
"matches" the measured one or not. A contradicted or unverifiable sentence gets a short plain
reason. The full numbers stay in the stored evidence (ClaimEvidence).
"""

from pydantic import BaseModel

from app.inference.contract import Hemisphere
from app.reports.contract import (
    Certainty,
    ClaimCheck,
    ClaimEvidence,
    ClaimType,
    Polarity,
    RegionEvidence,
    SentenceCheck,
    SentenceStatus,
    SideEvidence,
)

VERIFIED = SentenceStatus.VERIFIED
CONTRADICTED = SentenceStatus.CONTRADICTED
CANNOT_VERIFY_LABEL = "Cannot verify"
NO_CLAIM_LABEL = "\N{EN DASH}"

_MATCHES = {
    ClaimType.LOCATION: "Location verified",
    ClaimType.VOLUME: "Matches the measured volume",
    ClaimType.SIZE: "Matches the measured size",
    ClaimType.MIDLINE_CROSSING: "Matches the outline",
}
_DIFFERS = {
    ClaimType.LOCATION: "Location contradicted",
    ClaimType.VOLUME: "Does not match the measured volume",
    ClaimType.SIZE: "Does not match the measured size",
    ClaimType.MIDLINE_CROSSING: "Contradicted by the outline",
}


class ShownCheck(BaseModel):
    """What the page and the PDF write beside a sentence."""

    status: SentenceStatus
    label: str
    reason: str | None  # only for contradicted and cannot verify
    claims: list[str]  # one line each, only when such a sentence holds several claims


def number(value: float) -> str:
    """24.1 -> "24.1", 46.0 -> "46"."""
    return f"{value:.1f}".removesuffix(".0")


def percent(share: float) -> str:
    """Never "0%" for a little, never "100%" for almost all."""
    if 0 < share < 0.01:
        return "under 1%"
    if 0.99 < share < 1:
        return "over 99%"
    return f"{share * 100:.0f}%"


def claim_label(claim: ClaimCheck) -> str:
    if claim.status is VERIFIED:
        return _MATCHES[claim.type]
    if claim.status is not CONTRADICTED:
        return CANNOT_VERIFY_LABEL
    label, ev = _DIFFERS[claim.type], claim.evidence
    if claim.type is ClaimType.VOLUME and ev and ev.measured_ml is not None:
        return f"{label} (measured {number(ev.measured_ml)} mL)"
    if claim.type is ClaimType.SIZE and ev and ev.diameter_3d_mm is not None:
        return f"{label} (measured {number(ev.diameter_3d_mm)} mm)"
    return label


def _side_reason(ev: SideEvidence) -> str:
    left, right = ev.left_fraction, ev.right_fraction
    both = f"{percent(left)} left, {percent(right)} right"
    if ev.side is Hemisphere.MIDLINE:
        if ev.midline_structure_fraction < 0.5:  # by the scan's own middle (D242)
            return f"The middle of the head runs through the outline ({both})."
        share = percent(ev.midline_structure_fraction)
        return f"The outline is mostly in midline structures ({share})."
    if ev.side is Hemisphere.BILATERAL:
        return f"The outline is in both hemispheres ({both})."
    if ev.side is Hemisphere.CANNOT_VERIFY:
        return f"The outline does not lie clearly on one side ({both})."
    on_side, name = (left, "left") if ev.side is Hemisphere.LEFT else (right, "right")
    where = "in" if on_side == 1 else "mostly in"
    return f"The outline is {where} the {name} hemisphere ({percent(on_side)})."


def _region_reason(ev: RegionEvidence) -> str:
    name = f"{ev.side} {ev.region.value}" if ev.side else ev.region.value
    if ev.zone == "uncertain":
        return (
            f"The outline lies at the edge of the {name} ({percent(ev.fraction)} of it inside), "
            "so this cannot be decided."
        )
    if ev.fraction == 0:
        return f"No part of the outline is in the {name}."
    share = percent(ev.fraction)
    return f"{share[0].upper()}{share[1:]} of the outline is in the {name}."


def _crossing_reason(ev: SideEvidence, crossing: str) -> str:
    split = f"{percent(ev.left_fraction)} left, {percent(ev.right_fraction)} right"
    if crossing == "yes":
        return f"The outline crosses the midline ({split})."
    if crossing == "no":
        return f"The outline does not cross the midline ({split})."
    return f"The outline is too close to the midline to decide ({split})."


def _claim_reason(claim: ClaimCheck, ev: ClaimEvidence) -> str:
    if ev.midline_crossing and ev.sides:
        return _crossing_reason(ev.sides, ev.midline_crossing)
    if ev.sides:
        return _side_reason(ev.sides)
    if ev.regions:
        return " ".join(_region_reason(r) for r in ev.regions)
    if claim.polarity is Polarity.AFFIRMED and ev.measured_ml is not None:
        return f"The outline measures {number(ev.measured_ml)} mL."
    if claim.status is CONTRADICTED and ev.diameter_3d_mm is not None:
        text = f"The largest diameter of the outline is {number(ev.diameter_3d_mm)} mm"
        if ev.axial_diameter_mm is not None:
            text += f", {number(ev.axial_diameter_mm)} mm within one slice"
        return text + "."
    return ev.note  # already a plain reason: 2D, no T2, no orientation, not on the atlas grid


def claim_line(sentence: str, claim: ClaimCheck) -> str:
    """'"left insula": location left, insula, hedged. Location verified.'"""
    if claim.type is ClaimType.LOCATION:
        what = "location " + ", ".join(p for p in (claim.side, claim.region) if p is not None)
    elif claim.type is ClaimType.VOLUME:
        what = f"volume {number(claim.value_ml or 0)} mL"
    elif claim.type is ClaimType.SIZE:
        what = f"largest diameter {number(claim.max_diameter_mm or 0)} mm"
    else:
        what = "crosses the midline"
    flags = [
        *(["negated"] if claim.polarity is Polarity.NEGATED else []),
        *(["hedged"] if claim.certainty is Certainty.HEDGED else []),
    ]
    flagged = "".join(f", {flag}" for flag in flags)
    return f'"{sentence[claim.start : claim.end]}": {what}{flagged}. {claim_label(claim)}.'


def shown_check(sentence: str, check: SentenceCheck) -> ShownCheck:
    if check.status is SentenceStatus.NO_LOCATION_CLAIM:
        return ShownCheck(status=check.status, label=NO_CLAIM_LABEL, reason=None, claims=[])
    deciding = [c for c in check.claims if c.status is check.status]  # the worst one wins (D115)
    if check.status is SentenceStatus.CANNOT_VERIFY:
        label = CANNOT_VERIFY_LABEL
    elif deciding:
        label = ". ".join(dict.fromkeys(claim_label(c) for c in deciding))
    else:  # checked before claims were stored (D132)
        label = (_MATCHES if check.status is VERIFIED else _DIFFERS)[ClaimType.LOCATION]
    if check.status is VERIFIED:
        return ShownCheck(status=check.status, label=label, reason=None, claims=[])
    # The earlier test checker stored no evidence per claim: its own text is the reason.
    reasons = [_claim_reason(c, c.evidence) for c in deciding if c.evidence is not None]
    return ShownCheck(
        status=check.status,
        label=label,
        reason=" ".join(dict.fromkeys(reasons)) or check.evidence,
        claims=[claim_line(sentence, c) for c in check.claims] if len(check.claims) > 1 else [],
    )
