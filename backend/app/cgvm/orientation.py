"""Put every volume in one orientation (RAS+) before anything is measured on it (D139).

RAS+: the first voxel axis grows towards the patient's right, the second towards the front
(anterior), the third upwards (superior). The atlas is stored this way, and a mask is turned the
same way from its own header, so "left" always means the patient's left.
A NIfTI file whose qform and sform codes are both 0 records no orientation: turning it would be a
guess, so the caller must not use left/right or regions from it (as for the facts card).
"""

from __future__ import annotations

from typing import Any

import nibabel as nib
import numpy as np
import numpy.typing as npt
from nibabel import orientations

Affine = npt.NDArray[np.float64]


def has_orientation(header: Any) -> bool:
    """True if a NIfTI header records an orientation (qform or sform code above 0)."""
    return int(header["qform_code"]) > 0 or int(header["sform_code"]) > 0


def spacing_mm(affine: Affine) -> tuple[float, float, float]:
    sx, sy, sz = (float(v) for v in np.linalg.norm(np.asarray(affine)[:3, :3], axis=0))
    return (sx, sy, sz)


def to_ras(data: npt.NDArray[Any], affine: Affine) -> tuple[npt.NDArray[Any], Affine]:
    """Reorder and flip the voxel axes so the array is RAS+; return it with its new affine.

    Only whole-axis flips and swaps: no resampling, so every voxel keeps its value.
    """
    if data.ndim != 3:
        raise ValueError("expected a 3D volume")
    affine = np.asarray(affine, dtype=np.float64)
    ornt = orientations.io_orientation(affine)
    out = orientations.apply_orientation(data, ornt)
    new_affine = affine @ orientations.inv_ornt_aff(ornt, data.shape)
    return np.ascontiguousarray(out), np.asarray(new_affine, dtype=np.float64)


def is_axis_aligned(affine: Affine, tolerance: float = 1e-3) -> bool:
    """True if each voxel axis runs along one world axis (no oblique tilt)."""
    rotation = np.asarray(affine)[:3, :3] / np.array(spacing_mm(affine))
    off_diagonal = rotation - np.diag(np.diag(rotation))
    return bool(np.all(np.abs(off_diagonal) <= tolerance))


def axcodes(affine: Affine) -> tuple[str, str, str]:
    a, b, c = nib.aff2axcodes(np.asarray(affine))
    return (str(a), str(b), str(c))
