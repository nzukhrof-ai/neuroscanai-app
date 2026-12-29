"""Every number the mask facts rules use, in one place (D140).

The class holds the starting values. THRESHOLDS, at the end, is what the app uses: the setting
chosen by the tuning run and evaluated on 100 unseen cases (D148, D149; switched on in D197).

"At least" compares with >=, "under" with <. Fractions are shares of the tumor part that is measured
(the tumor core, or the whole tumor when the core is under core_min_ml or the mask has no core).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Thresholds:
    # Tumor core under this volume: the whole tumor is measured instead.
    core_min_ml: float = 1.0

    # Region involvement, three zones.
    involved_min_fraction: float = 0.10  # involved if at least 10% of the tumor ...
    involved_min_ml: float = 1.0  # ... or at least 1 mL is in the region
    not_involved_max_fraction: float = 0.01  # not involved if under 1% is in it ...
    not_involved_min_distance_mm: float = 5.0  # ... and the rest of the tumor is at least 5 mm away
    # otherwise uncertain

    # Side, checked in this order.
    midline_min_fraction: float = 0.50  # midline: at least 50% in midline structures
    side_min_fraction: float = 0.90  # left / right: at least 90% on that side
    bilateral_min_ml_each_side: float = 1.0  # bilateral: at least 1 mL on each side
    # otherwise cannot_verify

    # A tumor in the sella whose scan has its own middle (placement.py, D242): midline only if at
    # least this share lies on each side of it, and no shift within the error puts
    # side_min_fraction of it on one side.
    sella_midline_min_fraction: float = 0.25

    # Midline crossing.
    crossing_min_ml: float = 1.0  # yes if the smaller side has at least 1 mL ...
    crossing_min_fraction: float = 0.10  # ... or at least 10% of the tumor
    crossing_no_max_fraction: float = 0.01  # no if under 1% is across ...
    crossing_no_min_distance_mm: float = 5.0  # ... and the rest is at least 5 mm from the plane
    # otherwise uncertain

    # How far around the tumor distances to regions are measured. Farther regions are reported as
    # "more than this", which is enough for the 5 mm rule. Must be above
    # not_involved_min_distance_mm.
    distance_search_mm: float = 20.0

    # Next step (the checker): a size claim counts as verified if it lies between the largest axial
    # and the largest 3D diameter, widened by this much on each end (D141).
    size_claim_tolerance_mm: float = 5.0

    # A volume claim counts as verified within this share or this many mL of the measured volume,
    # whichever is larger (D143).
    volume_claim_tolerance_fraction: float = 0.10
    volume_claim_tolerance_ml: float = 2.0

    def __post_init__(self) -> None:
        if self.distance_search_mm <= max(
            self.not_involved_min_distance_mm, self.crossing_no_min_distance_mm
        ):
            raise ValueError("distance_search_mm must be above the distance thresholds")


THRESHOLDS = Thresholds(volume_claim_tolerance_ml=1.0, not_involved_min_distance_mm=3.0)
