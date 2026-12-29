"""DICOM files to one clean volume, keeping only an allowlist (D51).

What is read from each file, and nothing else: the pixels, Rows/Columns, PixelSpacing,
ImagePositionPatient, ImageOrientationPatient, SliceThickness, RescaleSlope/Intercept,
PhotometricInterpretation, NumberOfFrames, Modality, and, to decide the burned-in text warning,
BurnedInAnnotation, ImageType and SOPClassUID. SeriesInstanceUID is compared in memory only (one
series per upload) and never stored; so are PatientID, StudyInstanceUID and FrameOfReferenceUID,
which show whether the two files of a 3D study belong together (D177). Names, IDs, dates,
institution, private tags and every other UID stay behind, because the output is a new NIfTI file
built from the pixels and geometry (volume.nifti_gz). This is stricter than the DICOM PS3.15
Basic Profile.

Supported: single-frame, greyscale MR images; one file (2D) or one series (3D). Uncompressed, or
JPEG baseline, JPEG lossless, JPEG-LS and JPEG 2000 (dicom_pixels.py, D226): the same rules apply to
the decoded pixels.
"""

import dataclasses
import io
import zlib
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
import pydicom
from pydicom.dataset import Dataset
from pydicom.errors import InvalidDicomError

from app.worker import limits
from app.worker.errors import ErrorCode, ParseError
from app.worker.parsing.dicom_pixels import SUPPORTED, check_deflated, decode_pixels
from app.worker.parsing.volume import FloatArray, SeriesIdentity, Volume, check_shape

# Secondary Capture image storage classes: screenshots and scanned films, often with burned-in text.
_SECONDARY_CAPTURE = frozenset(
    {
        "1.2.840.10008.5.1.4.1.1.7",
        "1.2.840.10008.5.1.4.1.1.7.1",
        "1.2.840.10008.5.1.4.1.1.7.2",
        "1.2.840.10008.5.1.4.1.1.7.3",
        "1.2.840.10008.5.1.4.1.1.7.4",
    }
)
_GREYSCALE = frozenset({"MONOCHROME1", "MONOCHROME2"})
_LPS_TO_RAS = np.diag([-1.0, -1.0, 1.0, 1.0])
_SPACING_TOLERANCE = 0.1  # slices may differ from the usual gap by at most 10 %


@dataclass(frozen=True)
class Place:
    """The size of one slice and where it lies."""

    rows: int
    columns: int
    position: npt.NDArray[np.float64] | None
    orientation: npt.NDArray[np.float64] | None  # row direction (3), column direction (3)
    spacing: tuple[float, float] | None  # between rows, between columns (mm)


@dataclass(frozen=True)
class _Slice:
    pixels: FloatArray  # rows x columns
    identity: SeriesIdentity
    place: Place
    thickness: float | None
    burned_in: bool


def _floats(value: object, count: int) -> npt.NDArray[np.float64] | None:
    try:
        array = np.asarray([float(v) for v in value], dtype=np.float64)  # type: ignore[attr-defined]
    except (TypeError, ValueError):
        return None
    return array if array.shape == (count,) and np.all(np.isfinite(array)) else None


def identity_of(ds: Dataset) -> SeriesIdentity:
    return SeriesIdentity(
        patient=str(ds.get("PatientID", "") or "").strip(),
        study=str(ds.get("StudyInstanceUID", "") or "").strip(),
        series=str(ds.get("SeriesInstanceUID", "") or "").strip(),
        frame=str(ds.get("FrameOfReferenceUID", "") or "").strip(),
    )


def refuse_several_patients(identities: Iterable[SeriesIdentity]) -> None:
    """Two different patient IDs are two cases (D244). A missing ID says nothing."""
    if len({identity.patient for identity in identities} - {""}) > 1:
        raise ParseError(ErrorCode.SEVERAL_CASES)


def place_of(ds: Dataset, rows: int, columns: int) -> Place:
    spacing = _floats(ds.get("PixelSpacing"), 2)
    return Place(
        rows=rows,
        columns=columns,
        position=_floats(ds.get("ImagePositionPatient"), 3),
        orientation=_floats(ds.get("ImageOrientationPatient"), 6),
        spacing=(float(spacing[0]), float(spacing[1])) if spacing is not None else None,
    )


def burned_in(ds: Dataset) -> bool:
    if str(ds.get("BurnedInAnnotation", "")).strip().upper() == "YES":
        return True
    if str(ds.get("SOPClassUID", "")) in _SECONDARY_CAPTURE:
        return True
    image_type = ds.get("ImageType", [])
    values = [image_type] if isinstance(image_type, str) else list(image_type)
    return any("SCREEN" in str(v).upper() for v in values)


def read_file(blob: bytes, *, header_only: bool = False) -> Dataset:
    try:
        check_deflated(blob)
        return pydicom.dcmread(io.BytesIO(blob), force=False, stop_before_pixels=header_only)
    except ParseError:
        raise
    except (
        InvalidDicomError,
        EOFError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        zlib.error,
    ) as exc:
        raise ParseError(ErrorCode.UNREADABLE) from exc


def check_header(ds: Dataset) -> tuple[int, int]:
    """Rows and columns of an image that is accepted by what its tags say. Reads no pixels."""
    if str(ds.get("Modality", "")).strip().upper() != "MR":
        raise ParseError(ErrorCode.NOT_MRI)
    transfer_syntax = getattr(getattr(ds, "file_meta", None), "TransferSyntaxUID", None)
    if (
        transfer_syntax is not None
        and transfer_syntax.is_compressed
        and transfer_syntax not in SUPPORTED
    ):
        raise ParseError(ErrorCode.COMPRESSED_DICOM)
    if int(ds.get("NumberOfFrames", 1) or 1) > 1:
        raise ParseError(ErrorCode.MULTIFRAME_DICOM)
    photometric = str(ds.get("PhotometricInterpretation", "")).strip().upper()
    if photometric not in _GREYSCALE or int(ds.get("SamplesPerPixel", 1) or 1) != 1:
        raise ParseError(ErrorCode.NOT_GRAYSCALE)
    rows, columns = int(ds.get("Rows", 0) or 0), int(ds.get("Columns", 0) or 0)
    if rows < 1 or columns < 1:
        raise ParseError(ErrorCode.UNREADABLE)
    if max(rows, columns) > limits.MAX_VOLUME_SIDE:
        raise ParseError(ErrorCode.VOLUME_TOO_LARGE)
    return rows, columns


def read_slice(blob: bytes, voxels_left: int) -> _Slice | None:
    """One file, or None if it holds no image (for example a DICOMDIR). `voxels_left`: what the
    volume may still grow by, checked before the pixels are decoded."""
    ds = read_file(blob)
    if "PixelData" not in ds:
        return None
    rows, columns = check_header(ds)
    transfer_syntax = getattr(getattr(ds, "file_meta", None), "TransferSyntaxUID", None)
    compressed = transfer_syntax is not None and transfer_syntax.is_compressed
    photometric = str(ds.get("PhotometricInterpretation", "")).strip().upper()
    if rows * columns > voxels_left:
        raise ParseError(ErrorCode.VOLUME_TOO_LARGE)

    try:
        raw = (
            decode_pixels(ds, str(transfer_syntax), rows, columns) if compressed else ds.pixel_array
        )
    except (ParseError, MemoryError):
        raise
    except Exception as exc:  # damaged or truncated pixel data
        raise ParseError(ErrorCode.UNREADABLE) from exc
    if raw.shape != (rows, columns):
        raise ParseError(ErrorCode.UNREADABLE)
    slope = float(ds.get("RescaleSlope", 1) or 1)
    intercept = float(ds.get("RescaleIntercept", 0) or 0)
    pixels = raw.astype(np.float32) * np.float32(slope) + np.float32(intercept)
    if photometric == "MONOCHROME1":  # low values are white: turn round to the usual way
        pixels = pixels.max() - pixels

    thickness = _floats([ds.get("SliceThickness")], 1) if "SliceThickness" in ds else None
    return _Slice(
        pixels=pixels,
        identity=identity_of(ds),
        place=place_of(ds, rows, columns),
        thickness=float(thickness[0]) if thickness is not None else None,
        burned_in=burned_in(ds),
    )


def _affine(
    orientation: npt.NDArray[np.float64],
    spacing: tuple[float, float],
    step: float,
    origin: npt.NDArray[np.float64],
) -> npt.NDArray[np.float64]:
    """Voxel (column, row, slice) -> RAS millimetres. DICOM positions are LPS."""
    row_dir, col_dir = orientation[:3], orientation[3:]
    normal = np.cross(row_dir, col_dir)
    lps = np.eye(4)
    lps[:3, 0] = row_dir * spacing[1]  # along a row = next column
    lps[:3, 1] = col_dir * spacing[0]  # down a column = next row
    lps[:3, 2] = normal * step
    lps[:3, 3] = origin
    return _LPS_TO_RAS @ lps


def _single(slice_: _Slice) -> Volume:
    data = slice_.pixels.T[:, :, np.newaxis]  # (columns, rows, 1)
    place = slice_.place
    assumed = False
    if place.orientation is not None and place.spacing is not None and place.position is not None:
        affine = _affine(place.orientation, place.spacing, slice_.thickness or 1.0, place.position)
    else:
        # No geometry: 1 mm pixels, treated as a plain axial slice, so a viewer shows the picture
        # the way it was stored and not turned by 180 degrees. Marked as assumed (D122).
        affine = _LPS_TO_RAS.copy()
        assumed = True
    return Volume(
        data=np.ascontiguousarray(data),
        affine=affine,
        burned_in_text=slice_.burned_in,
        orientation_missing=assumed,
    )


def stack(places: list[Place]) -> tuple[list[int], npt.NDArray[np.float64]]:
    """How slices form one volume: their order, and the affine of the (columns, rows, slices)
    volume. Refuses missing, duplicated or uneven slices. Uses the headers alone."""
    first = places[0]
    if first.orientation is None or first.spacing is None:
        raise ParseError(ErrorCode.IRREGULAR_SLICES)
    normal = np.cross(first.orientation[:3], first.orientation[3:])
    distances: list[float] = []
    for p in places:
        if (
            p.position is None
            or p.orientation is None
            or p.spacing is None
            or (p.rows, p.columns) != (first.rows, first.columns)
            or not np.allclose(p.orientation, first.orientation, atol=1e-4)
            or not np.allclose(p.spacing, first.spacing, atol=1e-4)
        ):
            raise ParseError(ErrorCode.IRREGULAR_SLICES)
        distances.append(float(np.dot(normal, p.position)))

    order = sorted(range(len(places)), key=distances.__getitem__)
    gaps = np.diff([distances[i] for i in order])
    step = float(np.median(gaps))
    if step < 1e-3 or np.any(np.abs(gaps - step) > _SPACING_TOLERANCE * step):
        raise ParseError(ErrorCode.IRREGULAR_SLICES)  # duplicates, missing or uneven slices
    check_shape((first.columns, first.rows, len(places)))
    origin = places[order[0]].position
    if origin is None:  # checked above
        raise ParseError(ErrorCode.IRREGULAR_SLICES)
    return order, _affine(first.orientation, first.spacing, step, origin)


def _series(slices: list[_Slice]) -> Volume:
    order, affine = stack([s.place for s in slices])
    data = np.stack([slices[i].pixels.T for i in order], axis=-1)  # (columns, rows, slices)
    return Volume(
        data=np.ascontiguousarray(data, dtype=np.float32),
        affine=affine,
        burned_in_text=any(s.burned_in for s in slices),
    )


def volume_from_dicom(files: list[bytes]) -> Volume:
    slices: list[_Slice] = []
    voxels_left = limits.MAX_VOLUME_VOXELS
    for blob in files:
        slice_ = read_slice(blob, voxels_left)
        if slice_ is None:
            continue
        voxels_left -= slice_.pixels.size
        slices.append(slice_)
    if not slices:
        raise ParseError(ErrorCode.NO_IMAGE_DATA)
    # One series records one patient, study and coordinate system; anything else is not one series.
    refuse_several_patients(s.identity for s in slices)
    if len({s.identity for s in slices}) > 1:
        raise ParseError(ErrorCode.MULTIPLE_SERIES)
    volume = _single(slices[0]) if len(slices) == 1 else _series(slices)
    return dataclasses.replace(volume, identity=slices[0].identity)
