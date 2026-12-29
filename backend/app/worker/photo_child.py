"""The child process that decodes a profile photo (D248).

    python -m app.worker.photo_child <PNG or JPEG>

Reads the upload from stdin and writes a new JPEG to stdout: upright, cut to a square from the
middle, at most 512 pixels a side, and made from the pixels alone, so EXIF (place, camera), XMP,
colour profiles, comments and anything hidden after the picture cannot survive. The size is checked
from the header before any pixel is decoded.

Like the scan parser it is started by app/worker/sandbox.py with no secrets. It sets its own memory
limit: the web process has several threads, so nothing may run between fork and exec there. Exit
code 0: done, 3: too many pixels, anything else: not readable. Nothing from the file is printed.
"""

import io
import sys

from PIL import Image, ImageOps

from app.worker import limits

PHOTO_SIDE = 512
MEMORY_BYTES = 1024 * 1024 * 1024
TOO_MANY_PIXELS = 3
_FORMATS = frozenset({"PNG", "JPEG"})
_SEE_THROUGH = frozenset({"P", "PA", "LA", "La", "RGBA", "RGBa"})  # put on white
_QUALITY = 88


class TooManyPixelsError(Exception):
    pass


def clean_photo(data: bytes, *, expected_format: str) -> bytes:
    if expected_format not in _FORMATS:
        raise ValueError(expected_format)
    Image.MAX_IMAGE_PIXELS = limits.MAX_IMAGE_PIXELS  # Pillow's own bomb check, as a backstop
    with Image.open(io.BytesIO(data), formats=[expected_format]) as image:
        width, height = image.size
        if max(width, height) > limits.MAX_IMAGE_SIDE or width * height > limits.MAX_IMAGE_PIXELS:
            raise TooManyPixelsError
        image.seek(0)
        upright = ImageOps.exif_transpose(image)
        if upright.mode in _SEE_THROUGH or "transparency" in upright.info:
            seen = upright.convert("RGBA")
            upright = Image.new("RGBA", seen.size, "white")
            upright.alpha_composite(seen)
        colour = upright.convert("RGB")
    side = min(colour.size)
    left, top = (colour.width - side) // 2, (colour.height - side) // 2
    square = colour.crop((left, top, left + side, top + side))
    if side > PHOTO_SIDE:
        square = square.resize((PHOTO_SIDE, PHOTO_SIDE), Image.Resampling.LANCZOS)
    clean = Image.frombytes("RGB", square.size, square.tobytes())  # nothing but the pixels
    out = io.BytesIO()
    clean.save(out, format="JPEG", quality=_QUALITY)
    return out.getvalue()


def _limit_memory() -> None:
    if sys.platform == "linux":  # Windows has no equivalent here (D54)
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def main() -> int:
    _limit_memory()
    try:
        photo = clean_photo(sys.stdin.buffer.read(), expected_format=sys.argv[1])
    except (TooManyPixelsError, Image.DecompressionBombError):
        return TOO_MANY_PIXELS
    except Exception:  # any other failure: the picture could not be read
        return 1
    sys.stdout.buffer.write(photo)
    return 0


if __name__ == "__main__":
    sys.exit(main())
