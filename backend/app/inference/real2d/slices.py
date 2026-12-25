"""The 2D image the real models see: an 8-bit greyscale picture (rows, columns), made like the
training images. numpy only: this runs in the parsing child, which never loads torch.

- PNG/JPEG: the cleaned greyscale pixels as they are. Training read every image with PIL and judged
  it in grey (the gatekeeper) or as RGB (the classifier); a grey image as RGB is three equal
  channels, which is what the classifier gets here too. A colour JPEG has been turned grey while
  cleaning (D51), so the classifier sees its grey version, not its colours (D154).
- A single DICOM slice: the training images from NIfTI (IXI) were the RAS-canonical slice turned
  by np.rot90 and made 8-bit by clipping to the 0.5 and 99.5 percentiles. The same is done here.
  Untested on DICOM files: no DICOM slice was in any training or test set (D154).
"""

import numpy as np
import numpy.typing as npt

from app.inference.analyzer import AnalysisInput
from app.inference.real2d.manifest import PERCENTILE_HIGH, PERCENTILE_LOW
from app.models import InputType

U8Image = npt.NDArray[np.uint8]


def to_u8(values: npt.NDArray[np.floating]) -> U8Image:
    """to_u8 of the training scripts: percentile clip, then 0-255."""
    a = np.asarray(values, dtype=np.float32)
    low, high = np.percentile(a, [PERCENTILE_LOW, PERCENTILE_HIGH])
    scaled = np.clip((a - low) / max(float(high - low), 1e-6), 0.0, 1.0) * 255
    result: U8Image = scaled.astype(np.uint8)
    return result


def mask_on_image(
    mask: U8Image, shape: tuple[int, int, int], *, from_volume: bool
) -> npt.NDArray[np.uint8]:
    """A mask drawn on the picture of `model_slice`, put back on the stored image's own axes: the
    reverse of what model_slice did. `shape` is the stored image's."""
    if not from_volume:
        placed = mask[:, :, np.newaxis]
    else:
        thin = [axis for axis, size in enumerate(shape) if size == 1]
        if len(thin) != 1:
            raise ValueError("a DICOM slice must be one voxel thick")
        placed = np.expand_dims(np.rot90(mask, -1), thin[0])
    if placed.shape != shape:
        raise ValueError("the mask does not fit the image")
    return np.ascontiguousarray(placed)


def model_slice(image: AnalysisInput, *, from_volume: bool) -> U8Image:
    """The 8-bit picture for the models. `from_volume` is True for a single DICOM slice (stored as
    a one-slice RAS+ volume), False for a PNG/JPEG (pixels are (rows, columns, 1), 0-255)."""
    if image.input_type is not InputType.IMAGE_2D:
        raise ValueError("the 2D models take 2D images only")
    pixels = image.pixels
    if not from_volume:
        if pixels.ndim != 3 or pixels.shape[2] != 1:
            raise ValueError("a PNG/JPEG must be (rows, columns, 1)")
        return np.ascontiguousarray(np.clip(pixels[:, :, 0], 0, 255).astype(np.uint8))
    thin = [axis for axis, size in enumerate(pixels.shape) if size == 1]
    if pixels.ndim != 3 or len(thin) != 1:
        raise ValueError("a DICOM slice must be one voxel thick and larger on its two other sides")
    plane = np.take(pixels, 0, axis=thin[0])  # the other two axes keep their RAS+ order
    return np.ascontiguousarray(to_u8(np.rot90(plane)))
