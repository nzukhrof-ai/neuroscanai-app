"""Which series an upload of a 3D study holds, and each usable one as its own zip (D227).

A folder or zip from a hospital often holds a whole examination. The headers are read first, one
file at a time and without the pixels, and the files are grouped by patient, study, series and
coordinate system. With one group there is nothing to choose. With several, a second pass writes
the files of each usable series to its own zip, and draws the middle slice, small, from its pixels
alone. The limits on a zip hold in both passes (archives.py).

What the list shows: series description, modality, number of images and date. A description that
holds the patient's name, an ID, the birth date or the accession number is left out. A series whose
image type often has text burned into the pixels gets no picture.
"""

import hashlib
import hmac
import io
import re
import warnings
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date

import numpy as np
from PIL import Image
from pydicom.dataset import Dataset

from app.models import UploadFormat
from app.worker import limits
from app.worker.errors import ErrorCode, ParseError
from app.worker.parsing.archives import each_dicom_file, gunzip_limited
from app.worker.parsing.dicom import (
    Place,
    burned_in,
    check_header,
    identity_of,
    place_of,
    read_file,
    read_slice,
    refuse_several_patients,
    stack,
)
from app.worker.parsing.nifti import read_nifti
from app.worker.parsing.volume import FloatArray, SeriesIdentity, canonical_grid
from app.worker.protocol import SeriesInfo

_NAMING_TAGS = (
    "PatientName",
    "PatientID",
    "OtherPatientIDs",
    "OtherPatientNames",
    "PatientBirthDate",
    "AccessionNumber",
)
_DATE_TAGS = ("SeriesDate", "AcquisitionDate", "ContentDate", "StudyDate")
_WORDS = re.compile(r"[^\W_]+")


@dataclass
class _Group:
    description: str | None
    modality: str | None
    date: str | None
    files: list[int] = field(default_factory=list)  # their places among the zip's DICOM files
    places: list[Place] = field(default_factory=list)
    problem: ErrorCode | None = None
    burned_in: bool = False


def _names_the_patient(description: str, ds: Dataset) -> bool:
    words = {word.casefold() for word in _WORDS.findall(description)}
    joined = "".join(_WORDS.findall(description)).casefold()
    for tag in _NAMING_TAGS:
        value = str(ds.get(tag, "") or "")
        parts = [part.casefold() for part in _WORDS.findall(value)]
        # A short part ("Li") must be a word of its own: it is inside many ordinary words.
        if any(part in words or (len(part) > 3 and part in joined) for part in parts):
            return True
        whole = "".join(parts)
        if len(whole) > 3 and whole in joined:
            return True
    return False


def _description(ds: Dataset) -> str | None:
    raw = str(ds.get("SeriesDescription", "") or "")
    text = " ".join("".join(c if c.isprintable() and c <= "\uffff" else " " for c in raw).split())
    # Checked before it is cut, or half a name could be left at the end.
    return None if not text or _names_the_patient(text, ds) else text[:64].strip()


def _date(ds: Dataset) -> str | None:
    for tag in _DATE_TAGS:
        value = str(ds.get(tag, "") or "").strip()
        if re.fullmatch(r"[0-9]{8}", value):
            try:
                return date(int(value[:4]), int(value[4:6]), int(value[6:])).isoformat()
            except ValueError:
                continue
    return None


def _modality(ds: Dataset) -> str | None:
    value = str(ds.get("Modality", "") or "").strip().upper()
    return value if re.fullmatch(r"[A-Z0-9]{1,16}", value) else None


def _groups(data: bytes) -> dict[SeriesIdentity, _Group]:
    groups: dict[SeriesIdentity, _Group] = {}
    for index, (_, blob) in enumerate(each_dicom_file(data)):
        ds = read_file(blob, header_only=True)
        if "Rows" not in ds:
            continue  # no image: a DICOMDIR or a report
        identity = identity_of(ds)
        group = groups.get(identity)
        if group is None:
            if len(groups) == limits.MAX_SERIES:
                refuse_several_patients([*groups, identity])
                raise ParseError(ErrorCode.TOO_MANY_SERIES)
            group = _Group(_description(ds), _modality(ds), _date(ds))
            groups[identity] = group
        elif group.description is not None and group.description != _description(ds):
            group.description = None  # one file's could name the patient
        group.files.append(index)
        group.burned_in = group.burned_in or burned_in(ds)
        try:
            rows, columns = check_header(ds)
            group.places.append(place_of(ds, rows, columns))
        except ParseError as exc:
            group.problem = group.problem or exc.code
    if not groups:
        raise ParseError(ErrorCode.NO_IMAGE_DATA)
    refuse_several_patients(groups)
    return groups


def _preview(pixels: FloatArray) -> bytes:
    """A small grey PNG, made from the pixels and nothing else."""
    pixels = np.nan_to_num(pixels, nan=0.0, posinf=0.0, neginf=0.0)
    low, high = np.percentile(pixels, (1, 99))
    grey = np.clip((pixels - low) / max(float(high - low), 1e-6), 0, 1) * 255
    image = Image.fromarray(grey.astype(np.uint8))
    image.thumbnail((limits.PREVIEW_SIDE, limits.PREVIEW_SIDE))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _key(key: bytes, value: str) -> str | None:
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()[:32] if value else None


def _info(
    number: int, identity: SeriesIdentity, group: _Group, key: bytes
) -> tuple[SeriesInfo, int | None]:
    """What the list says about a series, and which file of the zip is its middle slice."""
    shape, affine, middle = None, None, None
    problem = group.problem
    if problem is None:
        try:
            if len(group.places) == 1:
                raise ParseError(ErrorCode.STUDY_NOT_3D)
            order, native = stack(group.places)
            first = group.places[0]
            if 1 in (first.rows, first.columns):
                raise ParseError(ErrorCode.STUDY_NOT_3D)
            shape, grid = canonical_grid((first.columns, first.rows, len(order)), native)
            affine = tuple(float(v) for v in grid.ravel())
            middle = group.files[order[len(order) // 2]]
        except ParseError as exc:
            problem = exc.code
    info = SeriesInfo(
        number=number,
        description=group.description,
        modality=group.modality,
        images=len(group.files),
        date=group.date,
        problem=problem,
        patient_key=_key(key, identity.patient),
        study_key=_key(key, identity.study),
        series_key=_key(key, identity.series),
        shape=shape,
        affine=affine,
    )
    return info, middle


def _split(
    data: bytes, series: list[SeriesInfo], groups: list[_Group], middles: list[int | None]
) -> tuple[list[SeriesInfo], dict[str, bytes | memoryview]]:
    owner = {
        index: at
        for at, group in enumerate(groups)
        if series[at].problem is None
        for index in group.files
    }
    buffers = {at: io.BytesIO() for at in sorted(set(owner.values()))}
    zips = {at: zipfile.ZipFile(buffer, "w") for at, buffer in buffers.items()}
    previews: dict[int, bytes] = {}
    series = list(series)
    for index, (packed, blob) in enumerate(each_dicom_file(data)):
        at = owner.get(index)
        if at is None or series[at].problem is not None:
            continue
        # Packed only if it was: a compressed upload must not grow to its full size in memory, and
        # an empty slice that was not compressed would look like a zip bomb when it is.
        method = zipfile.ZIP_DEFLATED if packed else zipfile.ZIP_STORED
        zips[at].writestr(f"{index + 1:06d}.dcm", blob, method, compresslevel=1)
        if index != middles[at]:
            continue
        try:  # also shows whether its images can be read at all
            slice_ = read_slice(blob, limits.MAX_VOLUME_VOXELS)
        except ParseError as exc:
            series[at] = series[at].model_copy(update={"problem": exc.code})
            continue
        if slice_ is not None and not groups[at].burned_in:
            previews[at] = _preview(slice_.pixels)
    files: dict[str, bytes | memoryview] = {}
    for at, archive in zips.items():
        archive.close()
        if series[at].problem is None:
            files[f"series_{series[at].number}"] = buffers[at].getbuffer()
            if at in previews:
                files[f"preview_{series[at].number}"] = previews[at]
    return series, files


def list_series(
    upload_format: UploadFormat, data: bytes, key: bytes
) -> tuple[list[SeriesInfo], Mapping[str, bytes | memoryview]]:
    """The series of an upload, and their files when there are several to choose from. `key`: a
    random one, used for this upload only (SeriesInfo). A NIfTI file is one series."""
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        if upload_format in (UploadFormat.NIFTI, UploadFormat.NIFTI_GZ):
            volume = read_nifti(
                data if upload_format is UploadFormat.NIFTI else gunzip_limited(data)
            )
            columns, rows, slices = volume.data.shape
            shape, grid = canonical_grid((columns, rows, slices), volume.affine)
            known = not volume.orientation_missing
            info = SeriesInfo(
                number=1,
                images=1,
                shape=shape if known else None,
                affine=tuple(float(v) for v in grid.ravel()) if known else None,
            )
            return [info], {}
        if upload_format is not UploadFormat.DICOM_ZIP:
            raise ParseError(ErrorCode.STUDY_NOT_3D)
        found = _groups(data)
        listed = [_info(n, *item, key) for n, item in enumerate(found.items(), start=1)]
        series, middles = [one[0] for one in listed], [one[1] for one in listed]
        if len(series) == 1:
            return series, {}
        return _split(data, series, list(found.values()), middles)
