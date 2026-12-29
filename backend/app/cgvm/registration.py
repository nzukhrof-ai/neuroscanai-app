"""Where a 3D scan lies on the brain atlas (D240).

The region map only fits a brain that lies where the atlas's brain lies. The header cannot tell: a
scan may be on the atlas grid and still be tilted. So the brain itself is aligned to SRI24's tissue
map (SimpleITK: rotation, shift and one scale, mutual information), twice from two different
starting points, and the result is used only if

- the aligned brain covers the atlas brain well enough (MIN_OVERLAP), and
- both runs put the brain in the same place (MAX_DISAGREEMENT_MM).

A scan already on the atlas grid whose brain fits there as it is keeps its own position (that is
how the location rules were tuned and tested, D148). Otherwise the placement from here is used,
with POSITION_ERROR_MM (placement.py); if there is none, nothing about the location is said.

SimpleITK is imported here and nowhere else: only the 3D inference process uses this module.
Coordinates: atlas voxels, and voxels of the scan in RAS+ order times their size in mm.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt
import SimpleITK as sitk  # noqa: N813  # its usual name
from scipy import ndimage

from app.cgvm.atlas import load_template
from app.cgvm.placement import Placement

MIN_OVERLAP = 0.85
MAX_DISAGREEMENT_MM = 5.0
# How far a point of the brain may be from where the alignment puts it: left-right, front-back,
# up-down. Measured on 7 BraTS cases that lie on the atlas: 99% of the brain was within 5.4, 12.0
# and 11.7 mm of its place in the file, most of it a nod of the head by up to 8 degrees.
POSITION_ERROR_MM = (6.0, 12.0, 12.0)
# On the atlas grid: the brain fits as it is unless an alignment covers this much more.
MAX_GAIN = 0.05

THREADS = 4  # as the models
_TISSUE_GREY = {1: 0.35, 2: 0.7, 3: 1.0}

Matrix = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Alignment:
    """to_atlas: a voxel of the scan (RAS+) to a voxel of the atlas. The numbers are kept with the
    result for the audit; `placement` is None when the alignment is not good enough to use."""

    to_atlas: Matrix
    overlap: float  # Dice of the aligned brain and the atlas brain
    overlap_as_stored: float | None  # without aligning; only for a scan on the atlas grid
    disagreement_mm: float
    scale: float

    @property
    def usable(self) -> bool:
        return self.overlap >= MIN_OVERLAP and self.disagreement_mm <= MAX_DISAGREEMENT_MM

    @property
    def fits_as_stored(self) -> bool:
        stored = self.overlap_as_stored
        return stored is not None and stored >= max(MIN_OVERLAP, self.overlap - MAX_GAIN)

    @property
    def placement(self) -> Placement | None:
        if not self.usable:
            return None
        rows = tuple((float(a), float(b), float(c), float(d)) for a, b, c, d in self.to_atlas)
        return Placement(rows, POSITION_ERROR_MM)

    def as_json(self) -> dict[str, Any]:
        stored = self.overlap_as_stored
        return {
            "overlap": round(self.overlap, 3),
            "overlap_as_stored": None if stored is None else round(stored, 3),
            "disagreement_mm": round(self.disagreement_mm, 1),
            "scale": round(self.scale, 3),
        }


@dataclass(frozen=True)
class Target:
    """What scans are aligned to: a grey picture of the atlas brain, and the brain itself."""

    picture: npt.NDArray[np.float32]
    brain: npt.NDArray[np.bool_]

    @classmethod
    def from_tissues(cls, tissues: npt.NDArray[np.uint8]) -> Target:
        grey = np.zeros(tissues.shape, dtype=np.float32)
        for label, value in _TISSUE_GREY.items():
            grey[tissues == label] = value
        brain = ndimage.binary_fill_holes(ndimage.binary_closing(tissues > 0, iterations=3))
        return cls(
            np.asarray(ndimage.gaussian_filter(grey, 1.0), dtype=np.float32), np.asarray(brain)
        )


def _image(volume: npt.NDArray[Any], spacing: tuple[float, float, float]) -> Any:
    image = sitk.GetImageFromArray(np.ascontiguousarray(volume.transpose(2, 1, 0)))
    image.SetSpacing([float(s) for s in spacing])
    return image


def _run(fixed: Any, moving: Any, start: Any, seed: int) -> Any:
    """The similarity transform from atlas mm to scan mm."""
    initial = sitk.CenteredTransformInitializer(fixed, moving, sitk.Similarity3DTransform(), start)
    method = sitk.ImageRegistrationMethod()
    method.SetNumberOfThreads(THREADS)
    method.SetMetricAsMattesMutualInformation(48)
    method.SetMetricSamplingStrategy(method.RANDOM)
    method.SetMetricSamplingPercentage(0.1, seed)
    method.SetInterpolator(sitk.sitkLinear)
    method.SetOptimizerAsRegularStepGradientDescent(1.0, 1e-3, 150)
    method.SetOptimizerScalesFromPhysicalShift()
    method.SetShrinkFactorsPerLevel([4, 2, 1])
    method.SetSmoothingSigmasPerLevel([2, 1, 0])
    method.SetInitialTransform(initial, inPlace=False)
    found = method.Execute(fixed, moving)
    if found.GetName() == "CompositeTransform":
        found = found.GetNthTransform(0)
    return sitk.Similarity3DTransform(found.Downcast())


def _matrix(transform: Any) -> Matrix:
    """4 x 4, atlas mm to scan mm."""
    origin = np.array(transform.TransformPoint((0.0, 0.0, 0.0)))
    out = np.eye(4)
    for axis in range(3):
        unit = [0.0, 0.0, 0.0]
        unit[axis] = 1.0
        out[:3, axis] = np.array(transform.TransformPoint(unit)) - origin
    out[:3, 3] = origin
    return out


def _overlap(
    brain: npt.NDArray[np.bool_], target: npt.NDArray[np.bool_], atlas_to_scan: Matrix
) -> float:
    """Dice of the scan's brain, looked up at every atlas voxel, and the atlas brain."""
    moved = ndimage.affine_transform(
        brain.astype(np.uint8),
        atlas_to_scan[:3, :3],
        offset=atlas_to_scan[:3, 3],
        output_shape=target.shape,
        order=0,
    )
    total = int(moved.sum()) + int(target.sum())
    return 2 * int((moved.astype(bool) & target).sum()) / total if total else 0.0


def align(
    t1c: npt.NDArray[np.float32],
    brain: npt.NDArray[np.bool_],
    spacing: tuple[float, float, float],
    *,
    on_grid: bool,
    target: Target | None = None,
) -> Alignment:
    """`brain`: the scan's brain without a margin. `on_grid`: the scan has the atlas's shape and
    voxel size, so its own position can be tried. Raises RuntimeError when SimpleITK fails."""
    target = target if target is not None else Target.from_tissues(load_template())
    inside = t1c[brain]
    brightest = float(np.percentile(inside, 99)) if inside.size else 0.0
    if brightest <= 0:
        raise RuntimeError("no brain to align")
    grey = np.clip(t1c * brain / brightest, 0, 1.5).astype(np.float32)
    fixed, moving = _image(target.picture, (1.0, 1.0, 1.0)), _image(grey, spacing)
    starts = sitk.CenteredTransformInitializerFilter
    first = _run(fixed, moving, starts.MOMENTS, 1)
    one = _matrix(first)
    two = _matrix(_run(fixed, moving, starts.GEOMETRY, 2))

    points = np.argwhere(target.brain)[::997].astype(np.float64)
    apart = points @ (one - two)[:3, :3].T + (one - two)[:3, 3]
    atlas_to_scan = np.diag([1 / spacing[0], 1 / spacing[1], 1 / spacing[2], 1.0]) @ one
    return Alignment(
        to_atlas=np.asarray(np.linalg.inv(atlas_to_scan)[:3], dtype=np.float64),
        overlap=_overlap(brain, target.brain, atlas_to_scan),
        overlap_as_stored=_overlap(brain, target.brain, np.eye(4)) if on_grid else None,
        disagreement_mm=float(np.linalg.norm(apart, axis=1).max()),
        scale=float(first.GetScale()),
    )
