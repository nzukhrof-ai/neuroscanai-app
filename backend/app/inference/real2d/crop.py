"""The tumor type from the outlined tumor only (D185): the crop, and the calibrated ensemble.

The crop is `crop()` of ml/training/cls2d_crop.py as it runs without training's random changes: the
outline grown by a thin rim, everything outside it black, a square around it with a margin, resized
to 224 x 224. A test compares it with the training function, pixel for pixel.

Probabilities as in ml/training/cls2d_calibrate.py, not as in cls2d_crop.py (which has no T):
    mean over the 5 models of softmax(mean of the crop's and its mirror image's logits / T)
"""

import numpy as np
import numpy.typing as npt
import torch
import torch.nn.functional as F  # noqa: N812  # the training scripts' name
from scipy import ndimage

from app.inference.real2d.manifest import (
    CROP_CLASS_ORDER,
    CROP_SIZE,
    IMAGENET_MEAN,
    IMAGENET_STD,
)
from app.inference.real2d.preprocess import check_picture
from app.inference.real2d.slices import U8Image


def _grown(mask: npt.NDArray[np.bool_], rim: int) -> npt.NDArray[np.bool_]:
    """scipy's binary_dilation(mask, iterations=rim): every pixel at most `rim` steps (up, down,
    left, right) from the mask. Through the distance, because on an 8192-pixel image the rim is 123
    steps."""
    steps = ndimage.distance_transform_cdt(~mask, metric="taxicab")
    result: npt.NDArray[np.bool_] = steps <= rim
    return result


def crop_input(picture: U8Image, mask: npt.NDArray[np.bool_]) -> torch.Tensor:
    """(1, 3, 224, 224) float32: the outlined tumor and a thin rim, everything else black."""
    check_picture(picture)
    if mask.shape != picture.shape or not mask.any():
        raise ValueError("the outline must lie on the picture and mark at least one pixel")
    height, width = picture.shape
    rim = max(2, round(0.015 * max(height, width)))
    keep = _grown(mask, rim)
    a = np.where(keep, picture, 0).astype(np.float32) / 255.0
    ys, xs = np.where(keep)
    cy, cx = (ys.min() + ys.max()) / 2, (xs.min() + xs.max()) / 2
    side = max(ys.max() - ys.min(), xs.max() - xs.min()) * 1.25 + 16
    y0, x0, s = round(cy - side / 2), round(cx - side / 2), round(side)
    square = np.zeros((s, s), np.float32)
    top, left = max(y0, 0), max(x0, 0)
    bottom, right = min(y0 + s, height), min(x0 + s, width)
    square[top - y0 : bottom - y0, left - x0 : right - x0] = a[top:bottom, left:right]
    x = F.interpolate(
        torch.from_numpy(square)[None, None],
        size=(CROP_SIZE, CROP_SIZE),
        mode="bilinear",
        align_corners=False,
    ).repeat(1, 3, 1, 1)
    mean = torch.tensor(IMAGENET_MEAN).view(1, 3, 1, 1)
    std = torch.tensor(IMAGENET_STD).view(1, 3, 1, 1)
    return (x - mean) / std


def type_probabilities(
    models: tuple[torch.nn.Module, ...], x: torch.Tensor, temperature: float
) -> list[float]:
    """One calibrated probability per type, in CROP_CLASS_ORDER."""
    if not models or temperature <= 0:
        raise ValueError("need at least one model and a positive temperature")
    with torch.inference_mode():
        mirrored = torch.flip(x, [3])
        per_model = []
        for model in models:
            logits = (model(x) + model(mirrored)) / 2
            if logits.shape != (1, len(CROP_CLASS_ORDER)):
                raise ValueError("the classifier must give one logit per type")
            per_model.append(torch.softmax(logits / temperature, dim=1))
        probabilities = torch.stack(per_model).mean(dim=0)[0]
    return [float(p) for p in probabilities]
