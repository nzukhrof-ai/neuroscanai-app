"""Side and regions of a scan that had to be aligned to the atlas (D240).

An alignment is never exact. So a statement counts only if it is true wherever the tumor could
really be: the outline is laid on the region map at its aligned position and at positions shifted by
up to `error_mm` in every direction (left-right, front-back and up-down each have their own).
Involved, not involved, a side or a midline crossing is given when all of them agree; anything else
is "uncertain", which the checker answers with "cannot verify". Volume and diameters come from the
outline itself, not from the atlas.

Pure and deterministic. The alignment itself is made once, by the 3D process
(app/cgvm/registration.py), and stored with the result, so the facts card and the checker always
use the same one.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, replace
from typing import Any, TypeVar

import numpy as np
import numpy.typing as npt
from scipy import ndimage

from app.cgvm.atlas import FLAG_FILLED, FLAG_MIDLINE, Atlas, Side, label_value
from app.cgvm.mask_facts import (
    Crossing,
    Evidence,
    Involvement,
    MaskFacts,
    RegionFacts,
    Scheme,
    SideFacts,
    _choose_part,
    _crossing,
    _round,
    _side,
    hemisphere_zone,
    outline_facts,
)
from app.cgvm.orientation import Affine, spacing_mm, to_ras
from app.cgvm.thresholds import THRESHOLDS, Thresholds
from app.inference.contract import Hemisphere, Region

T = TypeVar("T")

MAX_LABEL = 256
MAX_ERROR_MM = 15.0  # distances to regions are measured up to 20 mm (Thresholds)


@dataclass(frozen=True)
class Placement:
    """matrix (3 x 4) takes a voxel of the scan, in RAS+ order, to a voxel of the atlas."""

    matrix: tuple[tuple[float, float, float, float], ...]
    error_mm: tuple[float, float, float]  # left-right, front-back, up-down

    def __post_init__(self) -> None:
        values = [v for row in self.matrix for v in row]
        if len(self.matrix) != 3 or len(values) != 12 or not all(map(math.isfinite, values)):
            raise ValueError("a placement needs 3 rows of 4 finite numbers")
        if len(self.error_mm) != 3 or not all(0 < e <= MAX_ERROR_MM for e in self.error_mm):
            raise ValueError("the position error is out of range")

    def array(self) -> npt.NDArray[np.float64]:
        return np.array(self.matrix, dtype=np.float64)

    def as_json(self) -> dict[str, Any]:
        return {"matrix": [list(row) for row in self.matrix], "error_mm": list(self.error_mm)}

    @classmethod
    def from_json(cls, value: object) -> Placement:
        """Raises ValueError for anything that is not a stored placement."""
        try:
            rows = tuple(tuple(float(v) for v in row) for row in value["matrix"])  # type: ignore[index]
            error = tuple(float(v) for v in value["error_mm"])  # type: ignore[index]
            if any(len(row) != 4 for row in rows):
                raise ValueError("a placement needs 3 rows of 4 numbers")
            return cls(rows, error)  # type: ignore[arg-type]
        except (KeyError, TypeError) as exc:
            raise ValueError("not a placement") from exc


def shifts(error_mm: tuple[float, float, float]) -> npt.NDArray[np.float64]:
    """No shift first, then 26 directions at half and at the whole error."""
    directions = np.array(
        [d for d in itertools.product((-1, 0, 1), repeat=3) if any(d)], dtype=np.float64
    )
    directions = directions / np.linalg.norm(directions, axis=1, keepdims=True) * error_mm
    return np.concatenate([np.zeros((1, 3)), directions / 2, directions])


def _lookup(volume: npt.NDArray[np.uint8], voxels: npt.NDArray[np.int64]) -> npt.NDArray[np.uint8]:
    """The volume's values at these voxels; 0 outside the grid."""
    inside = np.all((voxels >= 0) & (voxels < np.array(volume.shape)), axis=1)
    out = np.zeros(len(voxels), dtype=np.uint8)
    x, y, z = voxels[inside].T
    out[inside] = volume[x, y, z]
    return out


@dataclass(frozen=True)
class _Position:
    """The outline at one position on the atlas."""

    shares: npt.NDArray[np.float64]  # of the tumor, by label value
    filled: npt.NDArray[np.float64]
    sides: SideFacts


def _measure(
    points: npt.NDArray[np.float64], ml: float, atlas: Atlas
) -> tuple[_Position, npt.NDArray[np.int64], npt.NDArray[np.uint8]]:
    n = len(points)
    voxels = np.rint(points).astype(np.int64)
    labels, flags = _lookup(atlas.labels, voxels), _lookup(atlas.flags, voxels)
    right = points[:, 0] > atlas.midline_x
    right_share = _round(int(right.sum()) / n)
    left_share = _round(1.0 - right_share)
    larger = points[right if right_share >= left_share else ~right, 0]
    sides = SideFacts(
        left_fraction=left_share,
        right_fraction=right_share,
        left_ml=_round(left_share * ml),
        right_ml=_round(right_share * ml),
        midline_structure_fraction=_round(int(((flags & FLAG_MIDLINE) > 0).sum()) / n),
        distance_to_plane_mm=_round(
            float(np.abs(larger - atlas.midline_x).min()) * atlas.spacing_mm[0]
        ),
    )
    shares = np.bincount(labels, minlength=MAX_LABEL) / n
    filled = np.bincount(labels[(flags & FLAG_FILLED) > 0], minlength=MAX_LABEL) / n
    return _Position(shares, filled, sides), voxels, labels


def _agreed(values: list[T], otherwise: T) -> T:
    return values[0] if all(v == values[0] for v in values) else otherwise


def _distances(
    voxels: npt.NDArray[np.int64], atlas: Atlas, reach_mm: float
) -> tuple[npt.NDArray[np.int64], tuple[slice, ...]] | None:
    """The part of the atlas within reach of the tumor, and the tumor's voxels in it. None when the
    tumor lies outside the atlas."""
    margin = np.array([math.ceil(reach_mm / s) + 1 for s in atlas.spacing_mm])
    low = np.maximum(voxels.min(axis=0) - margin, 0)
    high = np.minimum(voxels.max(axis=0) + margin + 1, atlas.shape)
    if np.any(low >= high):
        return None
    return voxels - low, tuple(slice(int(a), int(b)) for a, b in zip(low, high, strict=True))


def placed_facts(
    mask: npt.NDArray[np.integer],
    affine: Affine,
    scheme: Scheme,
    placement: Placement,
    *,
    atlas: Atlas,
    thresholds: Thresholds = THRESHOLDS,
) -> MaskFacts:
    """As mask_facts, for an outline on the grid of a scan that was aligned to the atlas. The errors
    are those of mask_facts, without GridError."""
    t, error = thresholds, max(placement.error_mm)
    base = outline_facts(mask, affine, scheme, thresholds=t)
    data, ras_affine = to_ras(mask, affine)
    spacing = spacing_mm(ras_affine)
    voxel_ml = spacing[0] * spacing[1] * spacing[2] / 1000.0
    tumor, _, _ = _choose_part(data, scheme, voxel_ml, t)
    matrix = placement.array()
    points = np.argwhere(tumor).astype(np.float64) @ matrix[:, :3].T + matrix[:, 3]
    ml = base.volume_ml

    moves = shifts(placement.error_mm) / np.array(atlas.spacing_mm)
    measured = [_measure(points + move, ml, atlas) for move in moves]
    positions = [m[0] for m in measured]
    here, voxels, labels_here = measured[0]
    near = _distances(voxels, atlas, t.distance_search_mm)

    def evidence(values: tuple[int, ...]) -> Evidence:
        shares = [_round(float(p.shares[list(values)].sum())) for p in positions]
        distance: float | None = None
        outside = ~np.isin(labels_here, values)
        if not outside.any():
            distance = 0.0
        elif near is not None:
            local, box = near
            region = np.isin(atlas.labels[box], values)
            if region.any():
                to_region = ndimage.distance_transform_edt(~region, sampling=atlas.spacing_mm)
                inside = np.all((local >= 0) & (local < np.array(region.shape)), axis=1) & outside
                if inside.any():
                    x, y, z = local[inside].T
                    found = float(to_region[x, y, z].min())
                    distance = None if found > t.distance_search_mm else _round(found)
        if all(s >= t.involved_min_fraction or s * ml >= t.involved_min_ml for s in shares):
            status = Involvement.INVOLVED
        elif max(shares) < t.not_involved_max_fraction and (
            distance is None or distance >= t.not_involved_min_distance_mm + error
        ):
            status = Involvement.NOT_INVOLVED
        else:
            status = Involvement.UNCERTAIN
        filled = _round(float(here.filled[list(values)].sum()))
        return Evidence(status, shares[0], _round(shares[0] * ml), filled, distance)

    regions = []
    for region in Region:
        left, right = label_value(region, Side.LEFT), label_value(region, Side.RIGHT)
        regions.append(
            RegionFacts(region, evidence((left, right)), evidence((left,)), evidence((right,)))
        )

    def zone(side: Hemisphere) -> Involvement:
        return _agreed(
            [hemisphere_zone(side, p.sides, t) for p in positions], Involvement.UNCERTAIN
        )

    return replace(
        base,
        side=_agreed([_side(p.sides, t) for p in positions], Hemisphere.CANNOT_VERIFY),
        midline_crossing=_agreed([_crossing(p.sides, t) for p in positions], Crossing.UNCERTAIN),
        side_facts=here.sides,
        regions=tuple(regions),
        outside_atlas_fraction=_round(float(here.shares[0])),
        filled_fraction=_round(float(here.filled.sum())),
        on_atlas=True,
        position_error_mm=error,
        side_zones=(zone(Hemisphere.LEFT), zone(Hemisphere.RIGHT)),
    )
