"""PNG and JPEG uploads: re-encoded from their pixels only (D51).

The size is checked from the header before any pixel is decoded (decompression bombs). EXIF
orientation is applied, then the image is rebuilt from raw greyscale pixels and saved as a new PNG,
so EXIF, XMP, ICC profiles, text chunks and comments cannot survive. Animated images give their
first frame. The output is always PNG (lossless), also for a JPEG upload.
"""

import io
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
from PIL import Image, ImageOps, UnidentifiedImageError

from app.worker import limits
from app.worker.errors import ErrorCode, ParseError

_FORMATS = frozenset({"PNG", "JPEG"})
_HIGH_DEPTH = frozenset({"I", "I;16", "I;16B", "I;16L", "F"})


def _to_grey(image: Image.Image) -> Image.Image:
    if image.mode in _HIGH_DEPTH:
        values = np.asarray(image, dtype=np.float32)
        low, high = float(values.min()), float(values.max())
        scaled = (values - low) * (255.0 / (high - low)) if high > low else values * 0
        return Image.fromarray(np.clip(scaled, 0, 255).astype(np.uint8), mode="L")
    if image.mode == "P" or image.mode.endswith("A"):
        image = image.convert("RGBA")
    return image.convert("L")


@dataclass(frozen=True)
class CleanImage:
    png: bytes
    pixels: npt.NDArray[np.uint8]  # (rows, columns), the same values as the PNG


def clean_image(data: bytes, *, expected_format: str) -> CleanImage:
    """`expected_format` is "PNG" or "JPEG", as the magic bytes said; Pillow must agree."""
    if expected_format not in _FORMATS:
        raise ValueError(expected_format)
    Image.MAX_IMAGE_PIXELS = limits.MAX_IMAGE_PIXELS  # Pillow's own bomb check, as a backstop
    try:
        with Image.open(io.BytesIO(data), formats=[expected_format]) as image:
            if image.format != expected_format:
                raise ParseError(ErrorCode.UNREADABLE)
            width, height = image.size
            if (
                max(width, height) > limits.MAX_IMAGE_SIDE
                or width * height > limits.MAX_IMAGE_PIXELS
            ):
                raise ParseError(ErrorCode.IMAGE_TOO_LARGE)
            image.seek(0)
            upright = ImageOps.exif_transpose(image)
            grey = _to_grey(upright)
            pixels = grey.tobytes()
            size = grey.size
    except ParseError:
        raise
    except Image.DecompressionBombError as exc:
        raise ParseError(ErrorCode.IMAGE_TOO_LARGE) from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError) as exc:
        raise ParseError(ErrorCode.UNREADABLE) from exc

    clean = Image.frombytes("L", size, pixels)  # nothing but the pixels
    out = io.BytesIO()
    clean.save(out, format="PNG")
    width, height = size
    grid = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width)
    return CleanImage(png=out.getvalue(), pixels=grid)
