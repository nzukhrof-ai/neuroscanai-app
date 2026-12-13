"""What the parsing child sends back on stdout: a small JSON report plus named files.

    4 bytes: header length (big-endian) | header (JSON) | the files' bytes, one after another
    header = {"report": {...}, "files": [["image", <length>], ...]}

The parent treats the child's output as untrusted: the header size is capped, the report is checked
by a strict model (unknown fields refused), only expected file names are accepted, and the lengths
must add up exactly. JSON only; nothing is unpickled.
"""

import json
import struct
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from app.models import InputType
from app.worker.errors import ErrorCode
from app.worker.parsing.clean import ImageFormat

MAX_HEADER_BYTES = 64 * 1024
FILE_NAMES = frozenset({"image"})


class ProtocolError(Exception):
    """The child's output is malformed."""


class ChildReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ok: bool
    error_code: ErrorCode | None = None
    input_type: InputType | None = None
    burned_in_text: bool = False
    image_format: ImageFormat | None = None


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
        report = ChildReport.model_validate(header["report"])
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
