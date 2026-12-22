"""Messages between the worker and its inference process (app/worker/inference_server.py, D152).

Every message is: 4 bytes length (big-endian) | JSON header | payload bytes (requests only).
    startup:  {"ready": true} or {"ready": false, "reason": "<UnavailableReason>"}
    request:  {"rows": R, "columns": C}  followed by R * C bytes (the uint8 picture, row by row)
    reply:    {"ok": true, "finding": {...}, "details": {...}} or {"ok": false}

The worker treats the replies as untrusted like the parsing child's output: strict models, size
caps, JSON only, nothing is unpickled.
"""

import json
import struct
from typing import IO, Any

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from app.inference.contract import Finding
from app.worker.protocol import MAX_PICTURE_SIDE

MAX_HEADER_BYTES = 64 * 1024


class InferenceProtocolError(Exception):
    """A message is malformed or the stream ended."""


class Ready(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    ready: bool
    reason: str | None = Field(default=None, max_length=64)


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    rows: int = Field(ge=1, le=MAX_PICTURE_SIDE)
    columns: int = Field(ge=1, le=MAX_PICTURE_SIDE)


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    ok: bool
    finding: Finding | None = None
    details: dict[str, JsonValue] | None = None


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


def read_reply(stream: IO[bytes]) -> Reply:
    try:
        # Validated from JSON text: strict mode accepts enum values as strings only in JSON mode.
        reply = Reply.model_validate_json(read_header(stream))
    except (ValidationError, UnicodeDecodeError) as exc:
        raise InferenceProtocolError("bad reply") from exc
    if reply.ok != (reply.finding is not None and reply.details is not None):
        raise InferenceProtocolError("reply does not match its status")
    return reply
