"""The 3D classifier's input, copied exactly from ml/training/cls3d_train_tumoronly.py (D176, D178).

The training script, run with NSA_TUMOR_ONLY=5, did per case (prep_case, then DS.__getitem__ with
no augmentation):
    T1C and mask in the closest RAS orientation (nib.as_closest_canonical)
    if a voxel side differs from 1 mm by more than 0.05: ndimage.zoom(v, zooms, order=1) for the
        image, order=0 for the mask
    brain = v > 0; v = (v - mean(v[brain])) / (std(v[brain]) + 1e-6) * brain
    c = round(mean position of the voxels with mask > 0); pad 56 voxels of 0 on every side
    a 112 cube round c, stored as float16 (the mask as uint8), read back as float32
    the central 96 cube (offset 8: no random shift at test time)
    x = x * binary_dilation(m > 0, iterations=5)  (scipy's default cross, 5 steps along the axes)
The model then sees (1, 1, 96, 96, 96) and its left-right flip (app/inference/real3d/predict.py).

Differences from training, recorded in D178: the mask is the PREDICTED whole tumor (core + edema,
after the specks were removed), not the ground truth; the volumes come from the app's cleaning,
already in the closest RAS orientation (the same function, nib.as_closest_canonical, would leave
them as they are). numpy and scipy only.
"""

import numpy as np
import numpy.typing as npt
from scipy import ndimage

CUBE = 96  # the model's input side, voxels at 1 mm
CACHE = 112  # the stored cube in training, from which the central CUBE is taken
TUMOR_ONLY_ITERATIONS = 5  # NSA_TUMOR_ONLY=5
ZOOM_TOLERANCE = 0.05


def resampled(
    t1c: npt.NDArray[np.float32], mask: npt.NDArray[np.bool_], zooms: tuple[float, float, float]
) -> tuple[npt.NDArray[np.float32], npt.NDArray[np.float32]]:
    """1 mm voxels, as training: only when a voxel side is off by more than 0.05 mm."""
    v = t1c.astype(np.float32)
    m = mask.astype(np.float32)
    z = np.array(zooms[:3], float)
    if np.abs(z - 1).max() > ZOOM_TOLERANCE:
        v = ndimage.zoom(v, z, order=1)
        m = ndimage.zoom(m, z, order=0)
    return v, m


def classifier_cube(
    t1c: npt.NDArray[np.float32],
    whole_tumor: npt.NDArray[np.bool_],
    zooms: tuple[float, float, float],
) -> npt.NDArray[np.float32]:
    """The (96, 96, 96) float32 input. Raises ValueError for an empty mask or other shapes."""
    if t1c.ndim != 3 or t1c.shape != whole_tumor.shape:
        raise ValueError("the T1C and the mask must be 3D and on the same grid")
    if not whole_tumor.any():
        raise ValueError("no tumor voxel to centre the cube on")
    v, m = resampled(t1c, whole_tumor, zooms)
    brain = v > 0
    if not brain.any():
        raise ValueError("no brain voxel (all values 0 or below)")
    v = (v - v[brain].mean()) / (v[brain].std() + 1e-6) * brain  # z-score inside the brain
    c = np.round(np.argwhere(m > 0).mean(0)).astype(int)  # centre of the tumor
    h = CACHE // 2
    pad = [(h, h)] * 3
    v, m = np.pad(v, pad), np.pad(m, pad)
    c = c + h
    sl = tuple(slice(ci - h, ci + h) for ci in c)
    x = v[sl].astype(np.float16).astype(np.float32)  # stored as float16 in training
    mk = m[sl].astype(np.uint8)
    o = np.full(3, (CACHE - CUBE) // 2)
    inner = tuple(slice(k, k + CUBE) for k in o)
    x, mk = x[inner], mk[inner]
    x = x * ndimage.binary_dilation(mk > 0, iterations=TUMOR_ONLY_ITERATIONS)
    return np.ascontiguousarray(x, dtype=np.float32)
