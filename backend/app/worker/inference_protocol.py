"""Messages between the worker and its inference process (app/worker/inference_server.py, D152).

Every message is: 4 bytes length (big-endian) | JSON header | payload bytes.
    startup:  {"ready": true} or {"ready": false, "reason": "<UnavailableReason>"}
    request:  {"rows": R, "columns": C}  followed by R * C bytes (the uint8 picture, row by row)
    reply:    {"ok": true, "finding": {...}, "details": {...}, "mask_bytes": N} then N bytes: the
              uint8 outline (0/1) on the picture's grid, row by row; N is 0 without one.
              With ROBUST_2D_PREPROCESS=on also "seen": [rows, columns] and, after the outline, the
              picture as the models saw it (D258); with off never.
              Or {"ok": true, "refusal": "skull_stripped", "details": {...}}: no result (D188).
              Or {"ok": false, "error": {...}}: what went wrong, for the log (core/failures.py)

The worker treats the replies as untrusted like the parsing child's output: strict models, size
caps, JSON only, nothing is unpickled.
"""

import json
import struct
from typing import IO, Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from app.core.failures import FailureReport
from app.inference.contract import Finding
from app.worker.protocol import MAX_PICTURE_SIDE

MAX_HEADER_BYTES = 64 * 1024


class InferenceProtocolError(Exception):
    """A message is malformed or the stream ended."""


class Ready(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    ready: bool
    reason: str | None = Field(default=None, max_length=64)
    error: FailureReport | None = None  # what stopped it, for the log
    gpu_mb: int | None = Field(default=None, ge=0)  # the memory of the GPU it uses; None on a CPU


Side = Annotated[int, Field(ge=1, le=MAX_PICTURE_SIDE)]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    rows: int = Field(ge=1, le=MAX_PICTURE_SIDE)
    columns: int = Field(ge=1, le=MAX_PICTURE_SIDE)


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    ok: bool
    finding: Finding | None = None
    refusal: Literal["skull_stripped"] | None = None
    details: dict[str, JsonValue] | None = None
    mask_bytes: int = Field(default=0, ge=0, le=MAX_PICTURE_SIDE * MAX_PICTURE_SIDE)
    seen: tuple[Side, Side] | None = None
    error: FailureReport | None = None


def _read_exactly(stream: IO[bytes], size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            raise InferenceProtocolError("stream ended")
        data += chunk
    return data


def write_message(stream: IO[bytes], header: dict[str, Any], payload: bytes = b"") -> None:
    encoded = json.dumps(header, separators=(",", ":")).encode("utf-8")
    stream.write(struct.pack(">I", len(encoded)) + encoded + payload)
    stream.flush()


def read_header(stream: IO[bytes]) -> str:
    (length,) = struct.unpack(">I", _read_exactly(stream, 4))
    if length > MAX_HEADER_BYTES:
        raise InferenceProtocolError("header too long")
    return _read_exactly(stream, length).decode("utf-8", errors="strict")


def read_ready(stream: IO[bytes]) -> Ready:
    try:
        return Ready.model_validate_json(read_header(stream))
    except (ValidationError, UnicodeDecodeError) as exc:
        raise InferenceProtocolError("bad startup message") from exc


def read_request(stream: IO[bytes]) -> tuple[Request, bytes]:
    try:
        request = Request.model_validate_json(read_header(stream))
    except (ValidationError, UnicodeDecodeError) as exc:
        raise InferenceProtocolError("bad request") from exc
    return request, _read_exactly(stream, request.rows * request.columns)


def read_reply(stream: IO[bytes]) -> tuple[Reply, bytes, bytes]:
    """The reply, its mask and the picture the models saw (each empty without one).
    Whether the mask fits the picture is checked by the caller, which knows the picture."""
    try:
        # Validated from JSON text: strict mode accepts enum values as strings only in JSON mode.
        reply = Reply.model_validate_json(read_header(stream))
    except (ValidationError, UnicodeDecodeError) as exc:
        raise InferenceProtocolError("bad reply") from exc
    answered = (reply.finding is None) != (reply.refusal is None) and reply.details is not None
    if reply.ok != answered:
        raise InferenceProtocolError("reply does not match its status")
    if reply.finding is None and reply.mask_bytes:
        raise InferenceProtocolError("only a finding has a mask")
    if reply.seen is not None and not reply.ok:
        raise InferenceProtocolError("only an answer has a picture")
    mask = _read_exactly(stream, reply.mask_bytes) if reply.mask_bytes else b""
    seen = _read_exactly(stream, reply.seen[0] * reply.seen[1]) if reply.seen else b""
    return reply, mask, seen
