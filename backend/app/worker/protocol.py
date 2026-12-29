"""What the parsing child sends back on stdout: a small JSON report plus named files.

    4 bytes: header length (big-endian) | header (JSON) | the files' bytes, one after another
    header = {"report": {...}, "files": [["image", <length>], ["mask", <length>]]}

A 3D study (D177) also sends "image_t2", the cleaned T2 on the T1C's grid, and says whether the
files showed they are of the same patient and study (`study_match_checked`). A study without a T2
(D181) has neither; `t2_empty` says that the T2 sent holds nothing. Its two uploads go to
the child on stdin one after another, each after its length (pack_inputs).

For a 2D image the child does not analyse: it sends "picture", the 8-bit image the real 2D
models take (app/inference/real2d/slices.py), and the worker has it analysed (D152). `image_shape`
and `affine` say on which grid the outline must be stored.
For a study with the real 3D models (D178) the child does not analyse either: it sends the clean
voxels, "t1c_voxels" and "t2_voxels" (float32, C order, in the closest RAS+ orientation), with
their shape and grid (`volume_shape`, `affine`), and the worker's 3D inference process analyses
them.

For an upload that may hold several series (D227) the child sends `series`, what the list shows of
each, and, when there are several, the files of each usable one as its own zip ("series_<n>") and a
small picture of its middle slice ("preview_<n>").

The parent treats the child's output as untrusted: the header size is capped, the report is checked
by a strict model (unknown fields refused; the analyzer's finding is validated in pydantic's strict
JSON mode, so "true" is not a boolean and "0.9" is not a number), only expected file names are
accepted, and the lengths must add up exactly. JSON only; nothing is unpickled.
"""

import json
import re
import struct
from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.failures import FailureReport
from app.inference.contract import Finding
from app.models import InputType
from app.worker.errors import ErrorCode
from app.worker.limits import MAX_SERIES, MAX_VOLUME_SIDE, MAX_ZIP_ENTRIES
from app.worker.parsing.clean import ImageFormat

MAX_HEADER_BYTES = 64 * 1024
FILE_NAMES = frozenset({"image", "image_t2", "mask", "picture", "t1c_voxels", "t2_voxels"})
_SERIES_FILE = re.compile(r"(?:series|preview)_[1-9][0-9]?")
MAX_PICTURE_SIDE = 8192  # the largest 2D image accepted (limits.MAX_IMAGE_SIDE)
PictureSide = Annotated[int, Field(ge=1, le=MAX_PICTURE_SIDE)]
VolumeSide = Annotated[int, Field(ge=1, le=MAX_VOLUME_SIDE)]
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]


class ProtocolError(Exception):
    """The child's output is malformed."""


Key = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class SeriesInfo(BaseModel):
    """One series of an upload, for the list the user chooses from (D227). The description is left
    out when it holds something that names the patient."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    number: int = Field(ge=1, le=MAX_SERIES)
    description: str | None = Field(default=None, max_length=64)
    modality: str | None = Field(default=None, pattern=r"^[A-Z0-9]{1,16}$")
    images: int = Field(ge=1, le=MAX_ZIP_ENTRIES)
    date: str | None = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    problem: ErrorCode | None = None  # why it cannot be chosen
    # To compare two series: patient, study and series identifier, each hashed with a random key
    # that is used once and never stored. Null when the files do not record it.
    patient_key: Key | None = None
    study_key: Key | None = None
    series_key: Key | None = None
    # The grid in the closest RAS+ orientation; null when it is not known.
    shape: tuple[VolumeSide, VolumeSide, VolumeSide] | None = None
    affine: tuple[FiniteFloat, ...] | None = Field(default=None, min_length=16, max_length=16)


class ChildReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ok: bool
    error_code: ErrorCode | None = None
    error: FailureReport | None = None  # an unexpected error, for the log; without its text (D255)
    input_type: InputType | None = None
    burned_in_text: bool = False
    orientation_missing: bool = False
    image_format: ImageFormat | None = None
    model_name: str | None = Field(default=None, max_length=64)
    finding: Finding | None = None
    # Rows and columns of the "picture" file (uint8, row by row); set exactly for a 2D image.
    picture_shape: tuple[PictureSide, PictureSide] | None = None
    # The stored 2D image's own axes, set with picture_shape: the outline is drawn on the picture
    # and stored on these (D185). (rows, columns, 1) for a PNG; one side is 1 for a DICOM slice.
    image_shape: tuple[PictureSide, PictureSide, PictureSide] | None = None
    # 3D studies only (D177); null for a single upload.
    study_match_checked: bool | None = None
    t2_empty: bool = False
    # A study for the real 3D models (D178): the shape of the voxel files. `affine` is the grid (4 x
    # 4, row by row) of the clean image, on which the mask lies too; also set for a 2D image.
    volume_shape: tuple[VolumeSide, VolumeSide, VolumeSide] | None = None
    affine: tuple[FiniteFloat, ...] | None = Field(default=None, min_length=16, max_length=16)
    series: tuple[SeriesInfo, ...] | None = Field(default=None, max_length=MAX_SERIES)


def pack_inputs(files: list[bytes]) -> bytes:
    """Several uploads on one stdin: each as 8 bytes of length (big-endian), then its bytes."""
    return b"".join(struct.pack(">Q", len(f)) + f for f in files)


def unpack_inputs(blob: bytes, count: int) -> list[bytes]:
    """The reverse of pack_inputs; exactly `count` files and nothing after them."""
    files, offset = [], 0
    for _ in range(count):
        if offset + 8 > len(blob):
            raise ProtocolError("input too short")
        (length,) = struct.unpack(">Q", blob[offset : offset + 8])
        offset += 8
        if offset + length > len(blob):
            raise ProtocolError("input runs past the end")
        files.append(blob[offset : offset + length])
        offset += length
    if offset != len(blob):
        raise ProtocolError("unexpected trailing input")
    return files


def encode(report: ChildReport, files: dict[str, bytes]) -> bytes:
    return encode_header(report, files) + b"".join(files.values())


def encode_header(report: ChildReport, files: Mapping[str, bytes | memoryview]) -> bytes:
    """Everything before the files' bytes, for a child that writes them one by one."""
    header = json.dumps(
        {
            "report": report.model_dump(mode="json"),
            "files": [[name, len(content)] for name, content in files.items()],
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return struct.pack(">I", len(header)) + header


def decode(blob: bytes) -> tuple[ChildReport, dict[str, bytes]]:
    if len(blob) < 4:
        raise ProtocolError("output too short")
    (header_length,) = struct.unpack(">I", blob[:4])
    if header_length > MAX_HEADER_BYTES or 4 + header_length > len(blob):
        raise ProtocolError("bad header length")
    try:
        header: Any = json.loads(blob[4 : 4 + header_length])
        # Validated from JSON text, not from the parsed dict: in strict mode pydantic accepts
        # enum values as strings only in JSON mode.
        report = ChildReport.model_validate_json(json.dumps(header["report"]))
        listing = header["files"]
    except (ValueError, KeyError, TypeError, ValidationError) as exc:
        raise ProtocolError("bad header") from exc

    if not isinstance(listing, list):
        raise ProtocolError("bad file list")
    files: dict[str, bytes] = {}
    offset = 4 + header_length
    for item in listing:
        if (
            not isinstance(item, list)
            or len(item) != 2
            or not isinstance(item[0], str)
            or not (item[0] in FILE_NAMES or _SERIES_FILE.fullmatch(item[0]))
            or item[0] in files
            or not isinstance(item[1], int)
            or isinstance(item[1], bool)
            or item[1] < 0
        ):
            raise ProtocolError("bad file entry")
        end = offset + item[1]
        if end > len(blob):
            raise ProtocolError("file runs past the end")
        files[item[0]] = blob[offset:end]
        offset = end
    if offset != len(blob):
        raise ProtocolError("unexpected trailing data")
    return report, files
