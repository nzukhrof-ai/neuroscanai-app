"""What the parsing child sends back on stdout: a small JSON report plus named files.

    4 bytes: header length (big-endian) | header (JSON) | the files' bytes, one after another
    header = {"report": {...}, "files": [["image", <length>], ["mask", <length>]]}

For a 2D image the child does not analyse: it sends "picture", the 8-bit image the real 2D
models take (app/inference/real2d/slices.py), and the worker has it analysed (D152).

The parent treats the child's output as untrusted: the header size is capped, the report is checked
by a strict model (unknown fields refused; the analyzer's finding is validated in pydantic's strict
JSON mode, so "true" is not a boolean and "0.9" is not a number), only expected file names are
accepted, and the lengths must add up exactly. JSON only; nothing is unpickled.
"""

import json
import struct
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.inference.contract import Finding
from app.models import InputType
from app.worker.errors import ErrorCode
from app.worker.parsing.clean import ImageFormat

MAX_HEADER_BYTES = 64 * 1024
FILE_NAMES = frozenset({"image", "mask", "picture"})
MAX_PICTURE_SIDE = 8192  # the largest 2D image accepted (limits.MAX_IMAGE_SIDE)
PictureSide = Annotated[int, Field(ge=1, le=MAX_PICTURE_SIDE)]


class ProtocolError(Exception):
    """The child's output is malformed."""


class ChildReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ok: bool
    error_code: ErrorCode | None = None
    input_type: InputType | None = None
    burned_in_text: bool = False
    orientation_missing: bool = False
    image_format: ImageFormat | None = None
    model_name: str | None = Field(default=None, max_length=64)
    finding: Finding | None = None
    # Rows and columns of the "picture" file (uint8, row by row); set exactly for a 2D image.
    picture_shape: tuple[PictureSide, PictureSide] | None = None


def encode(report: ChildReport, files: dict[str, bytes]) -> bytes:
    header = json.dumps(
        {
            "report": report.model_dump(mode="json"),
            "files": [[name, len(content)] for name, content in files.items()],
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return struct.pack(">I", len(header)) + header + b"".join(files.values())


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
            or item[0] not in FILE_NAMES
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
