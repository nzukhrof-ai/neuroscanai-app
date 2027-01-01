"""The one picture in the PDF of a report: the scan with the tumor outline drawn on it (D259).

- 2D: the picture as the models saw it when that was stored (D258), otherwise the uploaded one.
- 3D: the axial slice of the T1C where the outline is largest, the same slice and the same way round
  as in the viewer (the patient's right is on the left). Without a tumor: the middle slice.

Everything happens in memory; nothing is written to disk. The PDF is made without the picture when
it cannot be made: `draw` logs a warning and gives None.
"""

import gzip
import logging
from dataclasses import dataclass
from io import BytesIO
from typing import Any

import nibabel as nib
import numpy as np
import numpy.typing as npt
from PIL import Image
from scipy import ndimage
from sqlalchemy.orm import Session

from app.core.file_types import is_2d_format
from app.inference.real2d.canonical import canonicalise
from app.inference.real2d.slices import U8Image, to_u8
from app.models import Analysis, FileKind, Scan, StoredFile
from app.services.scans import find_file, mask_of
from app.services.storage import FileStore
from app.services.uploads import MAX_3D_BYTES

logger = logging.getLogger(__name__)

# As in the viewer (frontend/lib/viewer/render.ts, DESIGN.md).
CORE_COLOUR, EDEMA_COLOUR = (34, 211, 238), (250, 204, 21)
CORE, EDEMA = 1, 2
LONG_SIDE = 900  # pixels of the finished picture
LINE = 3  # pixels

Slice = npt.NDArray[Any]


@dataclass(frozen=True)
class ReportPicture:
    png: bytes
    caption: str


class PictureError(Exception):
    """The stored files do not give a picture that is sure to be right."""


class _Slices:
    """The axial slices of one of our own .nii.gz files, one after the other, so a large scan is
    never unpacked as a whole. They lie in this order in the file (x fastest)."""

    def __init__(self, file: bytes) -> None:
        self._stream = gzip.GzipFile(fileobj=BytesIO(file))
        header = nib.Nifti1Header.from_fileobj(self._stream)
        shape = header.get_data_shape()
        if len(shape) != 3:
            raise PictureError("expected a 3D volume")
        self.shape = (int(shape[0]), int(shape[1]), int(shape[2]))
        self.spacing = tuple(float(size) for size in header.get_zooms()[:2])
        self._dtype = header.get_data_dtype()
        self._size = self.shape[0] * self.shape[1] * self._dtype.itemsize
        self._stream.read(int(header["vox_offset"]) - self._stream.tell())

    def next(self) -> Slice:
        raw = self._stream.read(self._size)
        if len(raw) != self._size:
            raise PictureError("the volume ends too early")
        return np.frombuffer(raw, self._dtype).reshape(self.shape[:2], order="F")

    def at(self, index: int) -> Slice:
        for _ in range(index):
            self.next()
        return self.next()


def _largest(mask: bytes) -> tuple[int, Slice]:
    """Several slices can tie: the middle one of those, as in the viewer."""
    volume = _Slices(mask)
    areas = [int(np.count_nonzero(volume.next())) for _ in range(volume.shape[2])]
    if not any(areas):
        raise PictureError("the outline is empty")
    ties = [index for index, area in enumerate(areas) if area == max(areas)]
    index = ties[len(ties) // 2]
    return index, _Slices(mask).at(index)


def _upright(axial: Slice) -> Slice:
    """Rows from the front of the head down, columns from the patient's right."""
    return np.ascontiguousarray(axial[::-1, ::-1].T)


def _from_volume(image: bytes, mask: bytes | None) -> bytes:
    volume = _Slices(image)
    index, outline = volume.shape[2] // 2, None
    if mask is not None:
        if _Slices(mask).shape != volume.shape:
            raise PictureError("the outline is not on the grid of the scan")
        index, labels = _largest(mask)
        outline = _upright(labels)
    grey = to_u8(_upright(volume.at(index)))
    across, down = volume.spacing
    return _drawn(grey, outline, pixel_ratio=down / across)


def _from_picture(image: bytes, mask: bytes | None, seen: bytes | None) -> bytes:
    grey = _grey(image)
    outline = None
    if mask is not None:
        labels = _Slices(mask)
        if labels.shape != (*grey.shape, 1):
            raise PictureError("the outline is not on the grid of the image")
        outline = labels.next()
    if seen is not None:
        # The outline is stored on the uploaded picture. The conversion is made again to get its
        # map, and must give the stored picture: otherwise the outline would be in a wrong place.
        again = canonicalise(grey)
        if not np.array_equal(again.picture, _grey(seen)):
            raise PictureError("the converted picture cannot be made again")
        grey = again.picture
        if outline is not None and again.changed:
            outline = ndimage.affine_transform(
                outline, again.matrix, again.offset, grey.shape, order=0, mode="constant", cval=0
            )
    if outline is not None and not outline.any():
        raise PictureError("the outline is empty")
    return _drawn(grey, outline, pixel_ratio=1.0)


def _grey(png: bytes) -> U8Image:
    with Image.open(BytesIO(png), formats=["PNG"]) as picture:
        return np.asarray(picture.convert("L"), dtype=np.uint8)


def _drawn(grey: U8Image, outline: Slice | None, *, pixel_ratio: float) -> bytes:
    """A PNG without any text or metadata. The lines lie just outside the area, so they hide
    nothing of it and a very small area still shows."""
    rows, columns = grey.shape
    scale = LONG_SIDE / max(rows * pixel_ratio, columns)
    size = (max(1, round(columns * scale)), max(1, round(rows * pixel_ratio * scale)))
    large = Image.fromarray(grey).resize(size, Image.Resampling.BICUBIC)
    pixels = np.array(large.convert("RGB"))
    if outline is not None:
        has_edema = bool((outline == EDEMA).any())
        areas = [(outline != 0, EDEMA_COLOUR if has_edema else CORE_COLOUR)]
        if has_edema:
            areas.append((outline == CORE, CORE_COLOUR))
        for area, colour in areas:
            # BOX keeps an area that is smaller than one pixel of the finished picture.
            full = Image.fromarray(area.astype(np.uint8) * 255).resize(size, Image.Resampling.BOX)
            inside = np.asarray(full) > 0
            pixels[ndimage.binary_dilation(inside, iterations=LINE) & ~inside] = colour
    out = BytesIO()
    Image.fromarray(pixels).save(out, "PNG")
    return out.getvalue()


def draw(
    store: FileStore,
    scan: Scan,
    analysis: Analysis,
    *,
    image: StoredFile | None,
    mask: StoredFile | None,
    seen: StoredFile | None,
) -> ReportPicture | None:
    """Keep the caption with the exact image that was drawn, including in exports."""
    try:
        if image is None:
            raise PictureError("the scan is not stored")
        if mask is None and analysis.facts.get("mask_file") is not None:
            raise PictureError("the outline is not stored")  # never shown as if there were none

        def read(stored: StoredFile | None) -> bytes | None:
            return None if stored is None else store.read_all(stored, max_bytes=MAX_3D_BYTES)

        no_tumor = analysis.facts.get("tumor_present") is False
        outline = None if no_tumor else read(mask)
        scan_file = store.read_all(image, max_bytes=MAX_3D_BYTES)
        if is_2d_format(scan.upload_format):
            png = _from_picture(scan_file, outline, read(seen))
        else:
            png = _from_volume(scan_file, outline)
        caption = "No tumor outline" if no_tumor else "Outline not available"
        return ReportPicture(png, "AI tumor outline" if outline is not None else caption)
    except Exception as exc:  # whatever it is, the report matters more than its picture
        reason = str(exc) if isinstance(exc, PictureError) else type(exc).__name__
        logger.warning("scan %s: the PDF has no picture: %s", scan.id, reason)
        return None


def picture_for_pdf(
    db: Session, store: FileStore, scan: Scan, analysis: Analysis
) -> ReportPicture | None:
    """The picture for a report the caller has already opened, so ownership was checked."""
    return draw(
        store,
        scan,
        analysis,
        image=find_file(db, scan, FileKind.IMAGE),
        mask=mask_of(db, scan, analysis),
        seen=find_file(db, scan, FileKind.CANONICAL),
    )
