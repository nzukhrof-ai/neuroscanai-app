"""Messages between the worker and its 3D inference process (inference3d_server.py, D178).

Framing as the 2D process (inference_protocol.py): 4 bytes length | JSON header | payload.
    startup:   {"ready": true} or {"ready": false, "reason": "<UnavailableReason>"}
    request:   {"shape": [x, y, z], "affine": [16 numbers], "orientation_known": bool}
               then the T1C and the T2, float32, x*y*z values each (C order, RAS as cleaned)
    progress:  {"progress": "segmenting" | "classifying" | "measuring"}, repeated about every
               HEARTBEAT_SECONDS while a step runs (the worker keeps the scan alive with it)
    reply:     {"ok": true, "finding": {...}, "details": {...}, "mask_bytes": N} then N bytes:
               the uint8 label map (0, 1 tumor core, 2 edema) on the T1C's grid; N is 0 without
               a tumor. Or {"ok": false, "reason": "out_of_memory" | "brain_not_found" |
               "model_unavailable" | "failed", "error": {...}}: what went wrong, for the log
               (core/failures.py; no text of a file, D238).

The worker treats every reply as untrusted: strict models, size caps, JSON only, nothing unpickled.
"""

import math
from typing import IO, Annotated, Literal

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, field_validator

from app.core.failures import FailureReport
from app.inference.contract import Finding
from app.worker.inference_protocol import InferenceProtocolError, _read_exactly, read_header
from app.worker.limits import MAX_VOLUME_SIDE, MAX_VOLUME_VOXELS

HEARTBEAT_SECONDS = 30.0
STEPS = ("segmenting", "classifying", "measuring")

Side = Annotated[int, Field(ge=1, le=MAX_VOLUME_SIDE)]


class StudyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    shape: tuple[Side, Side, Side]
    affine: tuple[float, ...] = Field(min_length=16, max_length=16)
    orientation_known: bool

    @field_validator("shape")
    @classmethod
    def _not_too_many(cls, shape: tuple[int, int, int]) -> tuple[int, int, int]:
        if math.prod(shape) > MAX_VOLUME_VOXELS:
            raise ValueError("too many voxels")
        return shape

    @field_validator("affine")
    @classmethod
    def _finite(cls, affine: tuple[float, ...]) -> tuple[float, ...]:
        if not all(math.isfinite(v) for v in affine):
            raise ValueError("the affine must be finite")
        return affine

    @property
    def voxels(self) -> int:
        return math.prod(self.shape)

    def affine_matrix(self) -> npt.NDArray[np.float64]:
        return np.array(self.affine, dtype=np.float64).reshape(4, 4)


class Progress(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    progress: Literal["segmenting", "classifying", "measuring"]


class StudyReply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    ok: bool
    finding: Finding | None = None
    details: dict[str, JsonValue] | None = None
    mask_bytes: int = Field(default=0, ge=0, le=MAX_VOLUME_VOXELS)
    reason: Literal["out_of_memory", "brain_not_found", "model_unavailable", "failed"] | None = None
    error: FailureReport | None = None


def read_study_request(stream: IO[bytes]) -> tuple[StudyRequest, bytes, bytes]:
    try:
        request = StudyRequest.model_validate_json(read_header(stream))
    except (ValidationError, UnicodeDecodeError) as exc:
        raise InferenceProtocolError("bad request") from exc
    size = request.voxels * 4
    return request, _read_exactly(stream, size), _read_exactly(stream, size)


def read_study_message(stream: IO[bytes]) -> Progress | tuple[StudyReply, bytes]:
    """The next message from the 3D process: a progress step, or the reply with its mask bytes."""
    try:
        text = read_header(stream)
    except UnicodeDecodeError as exc:
        raise InferenceProtocolError("bad message") from exc
    if text.startswith('{"progress"'):
        try:
            return Progress.model_validate_json(text)
        except ValidationError as exc:
            raise InferenceProtocolError("bad progress message") from exc
    try:
        reply = StudyReply.model_validate_json(text)
    except ValidationError as exc:
        raise InferenceProtocolError("bad reply") from exc
    if reply.ok != (reply.finding is not None and reply.details is not None):
        raise InferenceProtocolError("reply does not match its status")
    if not reply.ok and reply.mask_bytes:
        raise InferenceProtocolError("a failed reply carries no mask")
    return reply, _read_exactly(stream, reply.mask_bytes) if reply.mask_bytes else b""
