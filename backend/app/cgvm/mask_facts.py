"""Mask facts: what a tumor mask in SRI24 space says about side, regions, size and midline.

Decisions D139 to D141. A pure, deterministic function: no LLM, no randomness, no files written.
The same mask always gives the same facts. The checker (next step) compares report claims with them.

Input: a label map on the SRI24 grid (240 x 240 x 155 at 1 mm, in any axis order its header
records) and the label scheme it uses. The map is turned to RAS+ first; then voxel (i, j, k) is
atlas voxel (i, j, k). The origin in the header is not used: BraTS and the atlas files store
different origins for the same grid.

What is measured: the tumor core; the whole tumor if the core is under 1 mL or the scheme has no
core (the facts say which, and why). Rules and numbers: thresholds.py.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

import numpy as np
import numpy.typing as npt
from scipy import ndimage
from scipy.spatial import ConvexHull, QhullError
from scipy.spatial.distance import cdist

from app.cgvm.atlas import FLAG_FILLED, FLAG_MIDLINE, Atlas, Side, label_value, load_atlas
from app.cgvm.orientation import Affine, is_axis_aligned, spacing_mm, to_ras
from app.cgvm.thresholds import THRESHOLDS, Thresholds
from app.inference.contract import Hemisphere, Region


class Scheme(StrEnum):
    """Which label means what in the mask."""

    BRATS2021 = "brats2021"  # 1 necrotic core, 2 edema, 4 enhancing tumor
    BRATS2023 = "brats2023"  # 1 non-enhancing core (NETC), 2 edema (SNFH), 3 enhancing tumor
    DATASET501 = "dataset501"  # our nnU-Net Dataset501: 1 tumor core, 2 edema
    BINARY = "binary"  # 1 tumor, no core label


@dataclass(frozen=True)
class SchemeLabels:
    core: frozenset[int]
    whole: frozenset[int]


SCHEMES: dict[Scheme, SchemeLabels] = {
    Scheme.BRATS2021: SchemeLabels(core=frozenset({1, 4}), whole=frozenset({1, 2, 4})),
    Scheme.BRATS2023: SchemeLabels(core=frozenset({1, 3}), whole=frozenset({1, 2, 3})),
    Scheme.DATASET501: SchemeLabels(core=frozenset({1}), whole=frozenset({1, 2})),
    Scheme.BINARY: SchemeLabels(core=frozenset(), whole=frozenset({1})),
}


class TumorPart(StrEnum):
    TUMOR_CORE = "tumor_core"
    WHOLE_TUMOR = "whole_tumor"


class Involvement(StrEnum):
    INVOLVED = "involved"
    NOT_INVOLVED = "not_involved"
    UNCERTAIN = "uncertain"


class Crossing(StrEnum):
    YES = "yes"
    NO = "no"
    UNCERTAIN = "uncertain"


class EmptyMaskError(ValueError):
    """The mask holds no tumor voxel: there are no facts to measure."""


class GridError(ValueError):
    """The mask is not on the atlas grid (shape, voxel size or an oblique axis)."""


@dataclass(frozen=True)
class Evidence:
    """How much of the measured tumor sits in one region (or one side of it).

    fraction and volume_ml: the tumor inside it. filled_fraction: the part of fraction that lies in
    voxels the region got from the nearest-region fill, not from a source label. distance_mm: from
    the tumor voxels outside it to the nearest voxel in it (voxel centres; 0.0 if the whole tumor is
    inside it); None means farther than Thresholds.distance_search_mm.
    """

    status: Involvement
    fraction: float
    volume_ml: float
    filled_fraction: float
    distance_mm: float | None


@dataclass(frozen=True)
class RegionFacts:
    region: Region
    overall: Evidence  # both sides together
    left: Evidence
    right: Evidence


@dataclass(frozen=True)
class SideFacts:
    left_fraction: float
    right_fraction: float
    left_ml: float
    right_ml: float
    midline_structure_fraction: (
        float  # in corpus callosum, 3rd/4th ventricle, sellar, brainstem, vermis
    )
    distance_to_plane_mm: float  # from the larger side's voxels to the midsagittal plane


@dataclass(frozen=True)
class MaskFacts:
    part: TumorPart
    part_note: str | None  # why the whole tumor is measured, if it is
    orientation_known: bool
    volume_ml: float
    largest_diameter_3d_mm: float
    largest_axial_diameter_mm: float | None  # None when the orientation is unknown
    side: Hemisphere
    midline_crossing: Crossing
    side_facts: SideFacts | None  # None when the orientation is unknown
    regions: tuple[
        RegionFacts, ...
    ]  # every region in Region order; empty when the orientation is unknown
    outside_atlas_fraction: float  # tumor in voxels with no region (outside the atlas brain)
    filled_fraction: float  # tumor in voxels whose region came from the nearest-region fill
    # The tumor core alone, also when it is too small to be the measured part; None without a core.
    # This is the volume the facts card and the report state (D178, D198).
    core_volume_ml: float | None = None
    on_atlas: bool = True  # False: measured without the region map (outline_facts, D199)
    # Set by placement.placed_facts (D240): the scan was aligned to the atlas, and every status
    # above holds for each position within the allowed error (this is its largest direction).
    # side_zones: the left and the right half.
    position_error_mm: float | None = None
    side_zones: tuple[Involvement, Involvement] | None = None
    # Set when the side and the sellar region come from the closer placement round the sella (D242).
    sella_error_mm: float | None = None

    @property
    def stated_volume_ml(self) -> float:
        """The volume a report is held to: the core, or the whole tumor when there is no core."""
        return self.volume_ml if self.core_volume_ml is None else self.core_volume_ml


def _round(value: float) -> float:
    """Round away float noise so 1000 voxels of 0.001 mL compare as exactly 1 mL."""
    return round(value, 9)


def _max_distance(points: npt.NDArray[np.float64]) -> float:
    """Largest distance between any two points (mm), via the convex hull's corners."""
    if len(points) < 2:
        return 0.0
    if len(points) > points.shape[1] + 1:
        try:
            hull = ConvexHull(points, qhull_options="QJ")
            points = points[np.unique(hull.vertices)]
        except QhullError:
            pass  # degenerate set (all points on a line or plane): use every point
    best = 0.0
    for start in range(0, len(points), 1000):
        best = max(best, float(cdist(points[start : start + 1000], points).max()))
    return best


def _diameters(
    tumor: npt.NDArray[np.bool_], spacing: tuple[float, float, float], axial_known: bool
) -> tuple[float, float | None]:
    coords = np.argwhere(tumor).astype(np.float64) * np.array(spacing)
    three_d = _max_distance(coords)
    if not axial_known:
        return three_d, None
    axial = 0.0
    for z in np.unique(coords[:, 2]):
        axial = max(axial, _max_distance(coords[coords[:, 2] == z][:, :2]))
    return three_d, axial


def _status(
    fraction: float, volume_ml: float, distance_mm: float | None, t: Thresholds
) -> Involvement:
    if fraction >= t.involved_min_fraction or volume_ml >= t.involved_min_ml:
        return Involvement.INVOLVED
    far = distance_mm is None or distance_mm >= t.not_involved_min_distance_mm
    if fraction < t.not_involved_max_fraction and far:
        return Involvement.NOT_INVOLVED
    return Involvement.UNCERTAIN


def _crop_box(
    tumor: npt.NDArray[np.bool_], margin_vox: tuple[int, int, int]
) -> tuple[slice, slice, slice]:
    idx = np.argwhere(tumor)
    lo = np.maximum(idx.min(axis=0) - np.array(margin_vox), 0)
    hi = np.minimum(idx.max(axis=0) + np.array(margin_vox) + 1, tumor.shape)
    return (
        slice(int(lo[0]), int(hi[0])),
        slice(int(lo[1]), int(hi[1])),
        slice(int(lo[2]), int(hi[2])),
    )


def _core_ml(mask: npt.NDArray[np.integer], scheme: Scheme, voxel_ml: float) -> float | None:
    count = int(np.isin(mask, list(SCHEMES[scheme].core)).sum())
    return _round(count * voxel_ml) if count else None


def _choose_part(
    mask: npt.NDArray[np.integer], scheme: Scheme, voxel_ml: float, t: Thresholds
) -> tuple[npt.NDArray[np.bool_], TumorPart, str | None]:
    labels = SCHEMES[scheme]
    present = set(np.unique(mask).tolist()) - {0}
    unknown = present - labels.whole
    if unknown:
        raise ValueError(f"labels {sorted(unknown)} are not part of the {scheme.value} scheme")
    whole = np.isin(mask, list(labels.whole))
    if not whole.any():
        raise EmptyMaskError("the mask holds no tumor voxel")
    if not labels.core:
        return (
            whole,
            TumorPart.WHOLE_TUMOR,
            "The mask has no tumor core label; the whole tumor is measured.",
        )
    core = np.isin(mask, list(labels.core))
    core_ml = _round(int(core.sum()) * voxel_ml)
    if core_ml < t.core_min_ml:
        note = (
            f"The tumor core is {core_ml:.2f} mL, under {t.core_min_ml:g} mL; "
            "the whole tumor is measured."
        )
        return whole, TumorPart.WHOLE_TUMOR, note
    return core, TumorPart.TUMOR_CORE, None


def _side(sf: SideFacts, t: Thresholds) -> Hemisphere:
    if sf.midline_structure_fraction >= t.midline_min_fraction:
        return Hemisphere.MIDLINE
    if sf.left_fraction >= t.side_min_fraction:
        return Hemisphere.LEFT
    if sf.right_fraction >= t.side_min_fraction:
        return Hemisphere.RIGHT
    if min(sf.left_ml, sf.right_ml) >= t.bilateral_min_ml_each_side:
        return Hemisphere.BILATERAL
    return Hemisphere.CANNOT_VERIFY


def _crossing(sf: SideFacts, t: Thresholds) -> Crossing:
    smaller_ml = min(sf.left_ml, sf.right_ml)
    smaller_fraction = min(sf.left_fraction, sf.right_fraction)
    if smaller_ml >= t.crossing_min_ml or smaller_fraction >= t.crossing_min_fraction:
        return Crossing.YES
    if (
        smaller_fraction < t.crossing_no_max_fraction
        and sf.distance_to_plane_mm >= t.crossing_no_min_distance_mm
    ):
        return Crossing.NO
    return Crossing.UNCERTAIN


def hemisphere_zone(side: Hemisphere, sf: SideFacts, t: Thresholds) -> Involvement:
    """Rule 3 (D144): the three zones for one whole hemisphere, with the crossing numbers."""
    fraction, ml, other = (
        (sf.left_fraction, sf.left_ml, sf.right_fraction)
        if side is Hemisphere.LEFT
        else (sf.right_fraction, sf.right_ml, sf.left_fraction)
    )
    if fraction >= t.crossing_min_fraction or ml >= t.crossing_min_ml:
        return Involvement.INVOLVED
    if (
        fraction < t.crossing_no_max_fraction
        and fraction <= other
        and sf.distance_to_plane_mm >= t.crossing_no_min_distance_mm
    ):
        return Involvement.NOT_INVOLVED
    return Involvement.UNCERTAIN


def outline_facts(
    mask: npt.NDArray[np.integer],
    affine: Affine,
    scheme: Scheme,
    *,
    orientation_known: bool = True,
    thresholds: Thresholds = THRESHOLDS,
) -> MaskFacts:
    """Volume and diameters only, for a mask that cannot be laid on the region map: not on the atlas
    grid, or without a recorded orientation (D199). No side, no regions. The axial diameter needs an
    orientation and axes that are not tilted."""
    axial_known = orientation_known
    if orientation_known:
        mask, affine = to_ras(mask, affine)
        axial_known = is_axis_aligned(affine)
    spacing = spacing_mm(affine)
    voxel_ml = spacing[0] * spacing[1] * spacing[2] / 1000.0
    tumor, part, note = _choose_part(mask, scheme, voxel_ml, thresholds)
    three_d, axial = _diameters(tumor, spacing, axial_known=axial_known)
    return MaskFacts(
        part=part,
        part_note=note,
        orientation_known=orientation_known,
        volume_ml=_round(int(tumor.sum()) * voxel_ml),
        largest_diameter_3d_mm=_round(three_d),
        largest_axial_diameter_mm=None if axial is None else _round(axial),
        side=Hemisphere.CANNOT_VERIFY,
        midline_crossing=Crossing.UNCERTAIN,
        side_facts=None,
        regions=(),
        outside_atlas_fraction=0.0,
        filled_fraction=0.0,
        core_volume_ml=_core_ml(mask, scheme, voxel_ml),
        on_atlas=False,
    )


def mask_facts(
    mask: npt.NDArray[np.integer],
    affine: Affine,
    scheme: Scheme,
    *,
    orientation_known: bool = True,
    atlas: Atlas | None = None,
    thresholds: Thresholds = THRESHOLDS,
) -> MaskFacts:
    """Measure a tumor label map against the region map.

    orientation_known=False (NIfTI qform and sform codes both 0): side is cannot_verify, no regions,
    midline crossing uncertain, no axial diameter; volume and 3D diameter are still measured.
    Raises EmptyMaskError for a mask with no tumor, ValueError for labels outside the scheme or a
    mask that is not 3D, GridError if the mask is not on the atlas grid.
    """
    t = thresholds
    if mask.ndim != 3:
        raise ValueError("expected a 3D label map")
    if not np.issubdtype(mask.dtype, np.integer):
        raise ValueError("the label map must hold integers")

    if not orientation_known:
        return outline_facts(mask, affine, scheme, orientation_known=False, thresholds=t)

    atlas = atlas if atlas is not None else load_atlas()
    data, ras_affine = to_ras(mask, affine)
    spacing = spacing_mm(ras_affine)
    if data.shape != atlas.shape:
        raise GridError(f"mask shape {data.shape} is not the atlas grid {atlas.shape}")
    if not np.allclose(spacing, atlas.spacing_mm, atol=0.01):
        raise GridError(
            f"voxel size {spacing} mm is not the atlas voxel size {atlas.spacing_mm} mm"
        )
    if not is_axis_aligned(ras_affine):
        raise GridError("the mask's axes are tilted (oblique); it is not on the atlas grid")
    voxel_ml = atlas.voxel_ml
    tumor, part, note = _choose_part(data, scheme, voxel_ml, t)
    n = int(tumor.sum())
    three_d, axial = _diameters(tumor, spacing, axial_known=True)

    labels, flags = atlas.labels, atlas.flags
    filled = (flags & FLAG_FILLED) > 0
    midline_struct = (flags & FLAG_MIDLINE) > 0

    # Sides from the midsagittal plane (RAS+: a larger first index is further right).
    xs = np.argwhere(tumor)[:, 0].astype(np.float64)
    right_n = int((xs > atlas.midline_x).sum())
    left_n = n - right_n
    larger_xs = xs[xs > atlas.midline_x] if right_n >= left_n else xs[xs < atlas.midline_x]
    side_facts = SideFacts(
        left_fraction=_round(left_n / n),
        right_fraction=_round(right_n / n),
        left_ml=_round(left_n * voxel_ml),
        right_ml=_round(right_n * voxel_ml),
        midline_structure_fraction=_round(int(midline_struct[tumor].sum()) / n),
        distance_to_plane_mm=_round(float(np.abs(larger_xs - atlas.midline_x).min()) * spacing[0]),
    )

    # Regions. Counts use only the tumor's own voxels; distances are measured in a box around it.
    tumor_labels = labels[tumor]
    tumor_filled = filled[tumor]
    margin = tuple(int(np.ceil(t.distance_search_mm / s)) + 1 for s in spacing)
    box = _crop_box(tumor, (margin[0], margin[1], margin[2]))
    tumor_c, labels_c = tumor[box], labels[box]
    region_facts: list[RegionFacts] = []

    def evidence(
        values: tuple[int, ...], dist_to_region: npt.NDArray[np.float64] | None
    ) -> Evidence:
        in_region = np.isin(tumor_labels, values)
        count = int(in_region.sum())
        fraction = _round(count / n)
        volume = _round(count * voxel_ml)
        filled_fraction = _round(int((in_region & tumor_filled).sum()) / n)
        distance: float | None = None
        if dist_to_region is not None:
            outside = tumor_c & ~np.isin(labels_c, values)
            measured = 0.0 if not outside.any() else float(dist_to_region[outside].min())
            distance = None if measured > t.distance_search_mm else _round(measured)
        return Evidence(
            _status(fraction, volume, distance, t), fraction, volume, filled_fraction, distance
        )

    for region in Region:
        per_side: dict[Side, Evidence] = {}
        dists: list[npt.NDArray[np.float64]] = []
        for side in Side:
            value = label_value(region, side)
            in_crop = labels_c == value
            dist: npt.NDArray[np.float64] | None = None
            if in_crop.any():
                dist = np.asarray(
                    ndimage.distance_transform_edt(~in_crop, sampling=spacing), dtype=np.float64
                )
                dists.append(dist)
            per_side[side] = evidence((value,), dist)
        both = (label_value(region, Side.LEFT), label_value(region, Side.RIGHT))
        overall_dist = np.minimum.reduce(dists) if dists else None
        region_facts.append(
            RegionFacts(
                region, evidence(both, overall_dist), per_side[Side.LEFT], per_side[Side.RIGHT]
            )
        )

    return MaskFacts(
        part=part,
        part_note=note,
        orientation_known=True,
        volume_ml=_round(n * voxel_ml),
        largest_diameter_3d_mm=_round(three_d),
        largest_axial_diameter_mm=_round(axial) if axial is not None else None,
        side=_side(side_facts, t),
        midline_crossing=_crossing(side_facts, t),
        side_facts=side_facts,
        regions=tuple(region_facts),
        outside_atlas_fraction=_round(int((tumor_labels == 0).sum()) / n),
        filled_fraction=_round(int(tumor_filled.sum()) / n),
        core_volume_ml=_core_ml(data, scheme, voxel_ml),
    )


def restatus(facts: MaskFacts, thresholds: Thresholds) -> MaskFacts:
    """The same measurement judged with other thresholds (D146): region zones, side and midline
    crossing are derived again from the measured numbers, without measuring the mask again.

    Equal to calling mask_facts with these thresholds as long as core_min_ml and
    distance_search_mm (which change what is measured) are the ones the facts were measured with.
    """
    sf = facts.side_facts
    if not facts.orientation_known or sf is None:
        return facts
    if facts.position_error_mm is not None:
        raise ValueError("facts of an aligned scan must be measured again")
    t = thresholds

    def again(ev: Evidence) -> Evidence:
        return replace(ev, status=_status(ev.fraction, ev.volume_ml, ev.distance_mm, t))

    return replace(
        facts,
        regions=tuple(
            RegionFacts(r.region, again(r.overall), again(r.left), again(r.right))
            for r in facts.regions
        ),
        side=_side(sf, t),
        midline_crossing=_crossing(sf, t),
    )
