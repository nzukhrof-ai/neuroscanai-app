"""Where the sella and the middle of the head are in one 3D scan (D242).

The alignment of the whole brain (registration.py) allows for an error of up to 12 mm. That is too
much for a tumor of 1 to 2 cm in the sella, so for a tumor near it two more things are measured:

- the place of the sella: the 40 mm round it are aligned once more, to the MNI ICBM 152 head
  (2009c, symmetric). That template still has its skull, so the skull base counts too;
- the middle of the head: the plane that mirrors the left half of the scan onto the right half
  best, within 50 mm of the sella. No atlas is used for it.

The tumor's voxels count for neither: a tumor on one side must not pull the answer to its side.
The place is looked for from six starting points, as far apart as the brain's alignment can be
wrong: from a bad start the search can end up 2 cm away. The best match counts, if at least three
starts lead there and no other place matches nearly as well. The middle is measured twice. Without
that agreement there is no answer, and the scan keeps what the alignment of the whole brain gives.
The tumor type is never asked: only where the outline lies decides whether this is tried.

SimpleITK is imported here and in registration.py only: only the 3D inference process uses both.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import SimpleITK as sitk  # noqa: N813  # its usual name
from scipy import ndimage, optimize

from app.cgvm.atlas import ATLAS_DIR, Atlas, Side, _load_volume, label_value
from app.cgvm.placement import Placement, SellaPlacement
from app.cgvm.registration import THREADS, Matrix, _image
from app.inference.contract import Region

TEMPLATE_FILE = "mni_sella_t1.nii.gz"
TEMPLATE_TABLE = "mni_sella.json"

RADIUS_MM = 40.0  # of the part that is aligned, round the middle of the sellar region
NEAR_MM = 35.0  # the tumor's centre may be this far from it, by the alignment of the brain
INSIDE_SHARE = 0.95  # of the tumor must lie within RADIUS_MM: nothing was aligned beyond it
TUMOR_MARGIN = 3  # voxels round the tumor that do not count either

# Where the search starts, in mm from the place the brain's alignment gives.
STARTS = ((3, 3, 3), (-3, -3, -3), (5, 9, 9), (-5, -9, 9), (-5, 9, -9), (5, -9, -9))
NEARLY_AS_GOOD = 0.8  # of the best match: such a place counts; wrong ones had under 0.4
MIN_AGREEING = 3  # starts that must lead to a match that counts

# The place is given up when ...
MAX_DISAGREEMENT_MM = 3.0  # ... places that match (nearly) as well are this far apart,
MAX_MOVE_MM = (6.0, 12.0, 12.0)  # ... it moved more than the brain's alignment can be wrong by,
SCALE_RANGE = (0.85, 1.18)  # ... or it had to be stretched like no head.
# The middle is given up when the two runs differ by this much, or the halves are not alike.
MAX_PLANE_DISAGREEMENT_MM = 1.5
MIN_LIKENESS = 0.6
PLANE_RADIUS_MM = 50.0
PLANE_POINTS = 12000

# How far both may be off: left-right, front-back, up-down; and the plane, along its normal (D242).
SELLA_ERROR_MM = (4.0, 5.0, 5.0)
PLANE_ERROR_MM = 3.0

Volume = npt.NDArray[np.float32]
Mask = npt.NDArray[np.bool_]
Spacing = tuple[float, float, float]


@dataclass(frozen=True)
class SellaTemplate:
    """The MNI head round the sella. to_atlas: its voxels to voxels of the region map."""

    picture: Volume
    to_atlas: Matrix  # 4 x 4

    @property
    def shape(self) -> tuple[int, int, int]:
        x, y, z = self.picture.shape
        return (x, y, z)


@lru_cache(maxsize=1)
def load_sella_template(directory: Path = ATLAS_DIR) -> SellaTemplate:
    data, _ = _load_volume(directory / TEMPLATE_FILE)
    table = json.loads((directory / TEMPLATE_TABLE).read_text(encoding="utf-8"))
    matrix = np.eye(4)
    matrix[:3] = np.array(table["to_atlas"], dtype=np.float64)
    return SellaTemplate(data.astype(np.float32), matrix)


@dataclass(frozen=True)
class SellaFit:
    """The numbers are kept with the result; `placement` is None when they are not good enough."""

    to_atlas: Matrix  # 3 x 4, a voxel of the scan (RAS+) to a voxel of the atlas
    agreeing: int  # of the STARTS
    disagreement_mm: float
    moved_mm: tuple[float, float, float]
    scale: float
    plane: tuple[float, float, float, float]
    plane_disagreement_mm: float
    likeness: float

    @property
    def reason(self) -> str | None:
        """Why it is not used."""
        if self.agreeing < MIN_AGREEING or self.disagreement_mm > MAX_DISAGREEMENT_MM:
            return "runs_disagree"
        if any(abs(m) > most for m, most in zip(self.moved_mm, MAX_MOVE_MM, strict=True)):
            return "moved_too_far"
        if not SCALE_RANGE[0] <= self.scale <= SCALE_RANGE[1]:
            return "scale"
        if self.plane_disagreement_mm > MAX_PLANE_DISAGREEMENT_MM:
            return "middle_runs_disagree"
        if self.likeness < MIN_LIKENESS:
            return "halves_not_alike"
        return None

    @property
    def placement(self) -> SellaPlacement | None:
        if self.reason is not None:
            return None
        rows = tuple((float(a), float(b), float(c), float(d)) for a, b, c, d in self.to_atlas)
        return SellaPlacement(rows, SELLA_ERROR_MM, self.plane, PLANE_ERROR_MM)

    def as_json(self) -> dict[str, Any]:
        return {
            "used": self.reason is None,
            "reason": self.reason,
            "agreeing": self.agreeing,
            "disagreement_mm": round(self.disagreement_mm, 1),
            "moved_mm": [round(m, 1) for m in self.moved_mm],
            "scale": round(self.scale, 3),
            "middle_disagreement_mm": round(self.plane_disagreement_mm, 1),
            "likeness": round(self.likeness, 2),
        }


def _apply(matrix: Matrix, points: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    return np.asarray(points @ matrix[:3, :3].T + matrix[:3, 3], dtype=np.float64)


def zone_voxels(atlas: Atlas) -> npt.NDArray[np.float64]:
    """The sellar region of the region map: its one definition, for every scan (D138, D242)."""
    values = [label_value(Region.SELLAR_REGION, side) for side in Side]
    return np.argwhere(np.isin(atlas.labels, values)).astype(np.float64)


def _box(
    centre: npt.NDArray[np.float64], reach: npt.NDArray[np.float64], shape: tuple[int, ...]
) -> tuple[npt.NDArray[np.int64], tuple[slice, ...]]:
    low = np.clip(np.floor(centre - reach).astype(np.int64), 0, np.array(shape))
    high = np.clip(np.ceil(centre + reach).astype(np.int64) + 1, 0, np.array(shape))
    return low, tuple(slice(int(a), int(b)) for a, b in zip(low, high, strict=True))


def _placed_image(volume: npt.NDArray[Any], low: npt.NDArray[np.float64], spacing: Spacing) -> Any:
    image = _image(volume, spacing)
    image.SetOrigin([float(v) for v in low])
    return image


def _to_matrix(transform: Any) -> Matrix:
    out = np.eye(4)
    origin = np.array(transform.TransformPoint((0.0, 0.0, 0.0)))
    for axis in range(3):
        unit = [0.0, 0.0, 0.0]
        unit[axis] = 1.0
        out[:3, axis] = np.array(transform.TransformPoint(unit)) - origin
    out[:3, 3] = origin
    return out


def _refine(
    template: SellaTemplate,
    centre: npt.NDArray[np.float64],
    t1c: Volume,
    tumor: Mask,
    spacing: Spacing,
    start: Matrix,
) -> tuple[Matrix, float]:
    """(the place, how badly it matches). start and place: voxels of the template to mm of the
    scan. Every run draws the same points of the template, so the matches can be compared."""
    low, box = _box(centre, np.full(3, RADIUS_MM), template.shape)
    fixed = template.picture[box]
    grid = np.indices(fixed.shape, dtype=np.float32)
    away = grid - (centre - low).astype(np.float32)[:, None, None, None]
    ball = np.asarray((away**2).sum(axis=0) <= RADIUS_MM**2)

    size = np.array(spacing)
    middle = _apply(start, centre[None])[0] / size
    moving_low, moving_box = _box(middle, (RADIUS_MM * 1.2 + 10) / size, t1c.shape)
    part = t1c[moving_box]
    if not np.any(part > 0):
        raise RuntimeError("the sella lies outside the scan")
    part = np.clip(part / np.percentile(part[part > 0], 98), 0, 1.3).astype(np.float32)
    counts = (part > 0) & ~ndimage.binary_dilation(tumor[moving_box], iterations=TUMOR_MARGIN)

    method = sitk.ImageRegistrationMethod()
    method.SetNumberOfThreads(THREADS)
    method.SetMetricAsMattesMutualInformation(40)
    method.SetMetricSamplingStrategy(method.RANDOM)
    method.SetMetricSamplingPercentage(0.3, 1)
    ones: Spacing = (1.0, 1.0, 1.0)
    fixed_low, scan_low = low.astype(np.float64), moving_low * size
    method.SetMetricFixedMask(_placed_image(ball.astype(np.uint8), fixed_low, ones))
    method.SetMetricMovingMask(_placed_image(counts.astype(np.uint8), scan_low, spacing))
    method.SetInterpolator(sitk.sitkLinear)
    method.SetOptimizerAsRegularStepGradientDescent(1.0, 1e-3, 120)
    method.SetOptimizerScalesFromPhysicalShift()
    method.SetShrinkFactorsPerLevel([4, 2, 1])
    method.SetSmoothingSigmasPerLevel([3, 1, 0])
    first = sitk.AffineTransform(3)
    first.SetMatrix([float(v) for v in start[:3, :3].ravel()])
    first.SetTranslation([float(v) for v in start[:3, 3]])
    method.SetMovingInitialTransform(first)
    change = sitk.Similarity3DTransform()
    change.SetCenter([float(v) for v in centre])
    method.SetInitialTransform(change, inPlace=True)
    method.Execute(_placed_image(fixed, fixed_low, ones), _placed_image(part, scan_low, spacing))
    place = np.asarray(start @ _to_matrix(change), dtype=np.float64)
    return place, float(method.GetMetricValue())


def _middle(
    t1c: Volume,
    tumor: Mask,
    spacing: Spacing,
    centre: npt.NDArray[np.float64],
    start: tuple[float, float, float],
    seed: int,
) -> tuple[npt.NDArray[np.float64], float]:
    """(the plane, how alike the halves are). The plane's four numbers times (i, j, k, 1) give how
    many mm a voxel of the scan lies to the right of it. centre: the sella, in voxels."""
    size = np.array(spacing)
    low, box = _box(centre, (PLANE_RADIUS_MM + 25) / size, t1c.shape)
    part, local = t1c[box], (centre - low) * size
    if not np.any(part > 0):
        raise RuntimeError("the sella lies outside the scan")
    picture = ndimage.gaussian_filter(
        np.clip(part / np.percentile(part[part > 0], 98), 0, 1.5).astype(np.float32),
        2.0 / size,
    )
    counts = (part > 0) & ~ndimage.binary_dilation(tumor[box], iterations=TUMOR_MARGIN)
    # Drawn first and measured after: a list of every voxel would take 150 MB.
    voxels = np.flatnonzero(counts)
    drawn = np.random.default_rng(seed).choice(
        voxels, min(len(voxels), 20 * PLANE_POINTS), replace=False
    )
    points = np.column_stack(np.unravel_index(drawn, counts.shape)) * size
    points = points[np.linalg.norm(points - local, axis=1) < PLANE_RADIUS_MM][:PLANE_POINTS]
    if len(points) < PLANE_POINTS / 2:
        raise RuntimeError("too little of the head round the sella")
    here = ndimage.map_coordinates(picture, (points / size).T, order=1)
    counted = counts.astype(np.float32)

    def normal(tilt: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
        vector = np.array([1.0, tilt[1], tilt[2]])
        return np.asarray(vector / np.linalg.norm(vector), dtype=np.float64)

    def unlike(tilt: npt.NDArray[np.float64]) -> float:
        across = normal(tilt)
        away = (points - local) @ across - tilt[0]
        mirrored = (points - 2 * away[:, None] * across) / size
        both = ndimage.map_coordinates(counted, mirrored.T, order=0) > 0
        if both.sum() < len(points) / 4:
            return 1.0
        there = ndimage.map_coordinates(picture, mirrored[both].T, order=1)
        if here[both].std() < 1e-6 or there.std() < 1e-6:
            return 1.0  # nothing to compare: never "alike"
        return -float(np.corrcoef(here[both], there)[0, 1])

    x, a, b = start
    simplex = [[x, a, b], [x + 3, a, b], [x, a + 0.06, b], [x, a, b + 0.06]]
    options = {"initial_simplex": simplex, "xatol": 0.01, "fatol": 1e-5, "maxiter": 150}
    found = optimize.minimize(unlike, [x, a, b], method="Nelder-Mead", options=options)
    across = normal(found.x)
    middle_mm = centre * size
    plane = np.append(across * size, -float(across @ middle_mm) - float(found.x[0]))
    return plane, -float(found.fun)


def is_near(
    tumor: Mask, placement: Placement, atlas: Atlas, spacing: Spacing, near_mm: float = NEAR_MM
) -> bool:
    """Whether the outline's centre lies near the sellar region."""
    where, zone = np.argwhere(tumor), zone_voxels(atlas)
    if not len(where) or not len(zone):
        return False
    matrix = np.eye(4)
    matrix[:3] = placement.array()
    centre = np.asarray(where.mean(axis=0), dtype=np.float64)
    middle = _apply(matrix, centre[None])[0]
    away = (middle - zone.mean(axis=0)) * np.array(atlas.spacing_mm)
    return bool(np.linalg.norm(away) <= near_mm)


def locate(
    t1c: Volume,
    tumor: Mask,
    spacing: Spacing,
    placement: Placement,
    *,
    atlas: Atlas,
    template: SellaTemplate | None = None,
) -> SellaFit | None:
    """None: the tumor is not near the sella, or reaches too far from it. t1c: with the skull base,
    if the scan has one. Raises RuntimeError when SimpleITK fails or the sella is outside."""
    if not is_near(tumor, placement, atlas, spacing):
        return None
    template = template if template is not None else load_sella_template()
    size = np.array(spacing)
    in_mm = np.diag([*spacing, 1.0])
    brain = np.eye(4)
    brain[:3] = placement.array()
    start = in_mm @ np.linalg.inv(brain) @ template.to_atlas  # template voxel -> scan mm
    from_atlas = np.asarray(np.linalg.inv(template.to_atlas), dtype=np.float64)
    zone = _apply(from_atlas, zone_voxels(atlas)[::53])
    centre = np.asarray(zone.mean(axis=0), dtype=np.float64)

    runs = []
    for away in STARTS:
        moved = start.copy()
        moved[:3, 3] += away
        runs.append(_refine(template, centre, t1c, tumor, spacing, moved))
    place, best = min(runs, key=lambda run: run[1])  # the score is negative: lower is better
    if best >= 0:
        raise RuntimeError("nothing round the sella matches")
    found = _apply(place, zone)
    good = [_apply(other, zone) for other, score in runs if score <= NEARLY_AS_GOOD * best]
    apart_mm = max(float(np.linalg.norm(other - found, axis=1).max()) for other in good)
    moved_by = (found - _apply(start, zone)).mean(axis=0)
    sella = _apply(place, centre[None])[0] / size

    points = np.argwhere(tumor)
    apart = np.linalg.norm((points - sella) * size, axis=1)
    if float((apart <= RADIUS_MM).mean()) < INSIDE_SHARE:
        return None

    first, likeness = _middle(t1c, tumor, spacing, sella, (4.0, 0.0, 0.0), 1)
    second, _ = _middle(t1c, tumor, spacing, sella, (-4.0, 0.05, -0.05), 2)
    # Where the tumor is, not at the sella only: a tilt counts more the farther away it is.
    sample = points[:: max(1, len(points) // 500)]
    ones = np.ones((len(sample), 1))
    differ = np.abs(np.hstack([sample, ones]) @ (first - second))

    to_atlas = template.to_atlas @ np.linalg.inv(np.linalg.inv(in_mm) @ place)
    return SellaFit(
        to_atlas=np.asarray(to_atlas[:3], dtype=np.float64),
        agreeing=len(good),
        disagreement_mm=apart_mm,
        moved_mm=(float(moved_by[0]), float(moved_by[1]), float(moved_by[2])),
        scale=float(np.cbrt(np.linalg.det(np.linalg.inv(start) @ place))),
        plane=(float(first[0]), float(first[1]), float(first[2]), float(first[3])),
        plane_disagreement_mm=float(differ.max()),
        likeness=likeness,
    )
