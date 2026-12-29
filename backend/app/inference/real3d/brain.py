"""The brain mask step for raw 3D scans (D239), as the pituitary training cases were prepared:
HD-BET on the T1C, its mask grown by a fixed 26 mm, and both volumes set to 0 outside it
(ml/training/prep3d_kaggle.py).

Why: the outline models normalise each volume over its voxels that are not 0. Their training scans
had no background there. A raw scan has noise in the air and all of the head and neck, so the
numbers they see are wrong and the outline runs into the scalp.

Raw or not is decided by how much of the T1C is not 0. A scan without its skull is a brain on 0:
the largest brains are under 2 litres. Everything else goes through HD-BET, so a scan that is
wrongly taken for raw only costs time. HD-BET that finds no plausible brain raises
BrainNotFoundError: the scan gets no result instead of an outline on wrong input.

This module imports torch and nnU-Net: only the 3D inference process imports it.
"""

import numpy as np
import numpy.typing as npt
import torch
from nnunetv2.inference.predict_from_raw_data import nnUNetPredictor
from scipy import ndimage

from app.inference.real3d.loading import BrainMask

Volume = npt.NDArray[np.float32]
Mask = npt.NDArray[np.bool_]

SKULL_REMOVED_MAX_ML = 2200.0  # not 0 in the T1C: BraTS cases have 1350 to 1570, raw ones 8500
BRAIN_MIN_ML, BRAIN_MAX_ML = 500.0, 2200.0  # HD-BET's own mask, before the margin


class BrainNotFoundError(Exception):
    """The brain mask step gave no plausible brain."""


def is_raw(t1c: Volume, ml_per_voxel: float) -> bool:
    return int(np.count_nonzero(t1c)) * ml_per_voxel > SKULL_REMOVED_MAX_ML


def largest_piece(mask: Mask) -> Mask:
    pieces, count = ndimage.label(mask)
    if count < 2:
        return mask
    sizes = np.bincount(pieces.ravel())
    sizes[0] = 0
    return np.asarray(pieces == int(sizes.argmax()))


def find_brain(
    model: BrainMask,
    t1c: Volume,
    zooms: tuple[float, float, float],
    device: torch.device,
    mirroring_axes: tuple[int, ...],
) -> Mask:
    """HD-BET's mask of a RAS volume, without a margin. As the hd-bet package runs it: nnU-Net's
    sliding window with step 0.5 and Gaussian weights; there mirroring is on for a GPU only."""
    predictor = nnUNetPredictor(
        tile_step_size=0.5,
        use_gaussian=True,
        use_mirroring=bool(mirroring_axes),
        perform_everything_on_device=device.type == "cuda",
        device=device,
        verbose=False,
        allow_tqdm=False,
    )
    predictor.manual_initialization(
        model.network.to(device),
        model.plans_manager,
        model.configuration_manager,
        [model.weights],
        model.dataset_json,
        model.trainer_name,
        mirroring_axes or None,
    )
    data = t1c.transpose(2, 1, 0)[None].astype(np.float32)
    seg = predictor.predict_single_npy_array(data, {"spacing": [float(z) for z in zooms[::-1]]})
    brain = largest_piece(np.asarray(seg).transpose(2, 1, 0) > 0)
    ml = float(int(brain.sum()) * float(np.prod(zooms)) / 1000.0)
    if not BRAIN_MIN_ML <= ml <= BRAIN_MAX_ML:
        raise BrainNotFoundError(f"the brain mask holds {ml:.0f} mL")
    return brain


def with_margin(brain: Mask, zooms: tuple[float, float, float], margin_mm: float) -> Mask:
    """Every voxel at most this far from the mask, measured in mm (not in voxels)."""
    distance = ndimage.distance_transform_edt(~brain, sampling=zooms)
    return np.asarray(distance <= margin_mm)
