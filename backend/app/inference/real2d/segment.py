"""The tumor outline on a 2D image (D185), step by step as in ml/training/seg2d_colab.py and the
segmentation block of ml/training/cls2d_crop.py:

    grey -> resize to 256 x 256 (bilinear) -> /255 -> three equal channels -> ImageNet normalise
    -> U-Net -> sigmoid, averaged with the mirrored image's -> tumor where the mean is above 0.5
    -> resized back to the image's own size (nearest)

Two masks come out of it, both on the image's own grid:
- `all_pieces`: everything outlined. Shown on the page, so no suspicious area is hidden.
- `largest_piece`: what the type classifier's crop is cut with, as in training.
Areas are measured on the 256 x 256 grid, in percent of the image, so they do not depend on how
large the picture was saved.
"""

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
import torch
from PIL import Image
from scipy import ndimage

from app.inference.real2d.manifest import (
    IMAGENET_MEAN,
    IMAGENET_STD,
    SEGMENTER_SIZE,
    SEGMENTER_THRESHOLD,
)
from app.inference.real2d.preprocess import check_picture
from app.inference.real2d.slices import U8Image

BoolImage = npt.NDArray[np.bool_]


@dataclass(frozen=True)
class Outline:
    all_pieces: BoolImage
    largest_piece: BoolImage
    pieces: int
    area_percent: float  # of all pieces
    largest_percent: float


def segmenter_input(picture: U8Image) -> torch.Tensor:
    """(1, 3, 256, 256) float32."""
    check_picture(picture)
    small = Image.fromarray(picture).resize(
        (SEGMENTER_SIZE, SEGMENTER_SIZE), Image.Resampling.BILINEAR
    )
    x = torch.from_numpy(np.asarray(small, np.float32) / 255.0)[None, None].repeat(1, 3, 1, 1)
    mean = torch.tensor(IMAGENET_MEAN).view(1, 3, 1, 1)
    std = torch.tensor(IMAGENET_STD).view(1, 3, 1, 1)
    return (x - mean) / std


def tumor_probability(segmenter: torch.nn.Module, x: torch.Tensor) -> npt.NDArray[np.float32]:
    """(256, 256): the mean of the image's and its mirror image's answer."""
    with torch.inference_mode():
        plain = torch.sigmoid(segmenter(x))
        mirrored = torch.sigmoid(segmenter(torch.flip(x, [3])))
        if plain.shape != (1, 1, SEGMENTER_SIZE, SEGMENTER_SIZE):
            raise ValueError("the segmenter must give one logit per pixel")
        mean = (plain + torch.flip(mirrored, [3])) / 2
    result: npt.NDArray[np.float32] = mean[0, 0].numpy()
    return result


def _at_image_size(mask: BoolImage, picture: U8Image) -> BoolImage:
    rows, columns = picture.shape
    large = Image.fromarray(mask.astype(np.uint8) * 255).resize(
        (columns, rows), Image.Resampling.NEAREST
    )
    result: BoolImage = np.asarray(large) > 127
    return result


def outline_from(probability: npt.NDArray[np.float32], picture: U8Image) -> Outline:
    tumor: BoolImage = probability > SEGMENTER_THRESHOLD
    labels, pieces = ndimage.label(tumor)
    largest = tumor
    if pieces > 1:
        sizes = ndimage.sum(tumor, labels, range(1, pieces + 1))
        largest = labels == 1 + int(np.argmax(sizes))
    return Outline(
        all_pieces=_at_image_size(tumor, picture),
        largest_piece=_at_image_size(largest, picture),
        pieces=int(pieces),
        area_percent=float(tumor.mean() * 100),
        largest_percent=float(largest.mean() * 100),
    )


def outline(segmenter: torch.nn.Module, picture: U8Image) -> Outline:
    return outline_from(tumor_probability(segmenter, segmenter_input(picture)), picture)
