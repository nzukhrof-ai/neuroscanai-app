"""The 3D inference process's messages (app/worker/inference3d_server.py, D178), with the analysis
replaced: startup, progress heartbeats, the reply with its label map, failures, and the
untrusted-reply checks on the worker's side. Synthetic volumes only."""

import io
import json
import struct
import threading
import time
from typing import Any

import numpy as np
import pytest
import torch

from app.inference.contract import Finding, Hemisphere, TumorLabel
from app.inference.real2d.loading import ModelUnavailableError, UnavailableReason
from app.inference.real3d import predict
from app.inference.real3d.brain import BrainNotFoundError
from app.worker import inference3d_server
from app.worker.inference3d_protocol import (
    Progress,
    StudyReply,
    read_study_message,
    read_study_request,
)
from app.worker.inference_protocol import InferenceProtocolError, write_message

SHAPE = (6, 5, 4)


def request_bytes(shape: tuple[int, int, int] = SHAPE, **header: Any) -> bytes:
    stream = io.BytesIO()
    n = int(np.prod(shape))
    write_message(
        stream,
        {"shape": list(shape), "affine": [float(v) for v in np.eye(4).ravel()],
         "orientation_known": True, **header},
        np.ones(n, np.float32).tobytes() + np.zeros(n, np.float32).tobytes(),
    )  # fmt: skip
    return stream.getvalue()


def messages(data: bytes) -> list[Any]:
    stream = io.BytesIO(data)
    out: list[Any] = []
    (length,) = struct.unpack(">I", stream.read(4))
    out.append(json.loads(stream.read(length)))  # the startup message
    while stream.tell() < len(data):
        out.append(read_study_message(stream))
    return out


def fake_analysis(monkeypatch: pytest.MonkeyPatch, tumor: bool = True, wait: float = 0.0) -> None:
    def analyze_study(
        models: Any, t1c: Any, t2: Any, affine: Any, known: Any, progress: Any, options: Any
    ) -> Any:
        assert t1c.shape == SHAPE and t1c.max() == 1.0 and t2.max() == 0.0
        progress("segmenting")
        time.sleep(wait)
        labels = np.zeros(SHAPE, np.uint8)
        if not tumor:
            return predict.Real3dResult(
                Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.97),
                labels,
                {"volumes": {"tumor_core_ml": 0.0, "whole_tumor_ml": 0.0}},
            )
        progress("classifying")
        progress("measuring")
        labels[1:3, 1:3, 1:3] = 1
        labels[3, 3, 3] = 2
        finding = Finding(
            is_brain_mri=True, label=TumorLabel.GLIOMA, confidence=0.9, volume_ml=0.1,
            hemisphere=Hemisphere.CANNOT_VERIFY,
        )  # fmt: skip
        return predict.Real3dResult(finding, labels, {"volumes": {"tumor_core_ml": 0.01}})

    monkeypatch.setattr(predict, "analyze_study", analyze_study)


def serve(data: bytes, load: Any = lambda: object(), **kwargs: Any) -> list[Any]:
    out = io.BytesIO()
    assert inference3d_server.serve(load, io.BytesIO(data), out, **kwargs) == 0
    return messages(out.getvalue())


def test_a_study_gets_progress_steps_then_the_finding_and_label_map(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_analysis(monkeypatch)
    got = serve(request_bytes())
    assert got[0] == {"ready": True}
    steps = [m.progress for m in got[1:] if isinstance(m, Progress)]
    assert steps == ["segmenting", "classifying", "measuring"]
    reply, mask = got[-1]
    assert reply.ok and reply.finding.label is TumorLabel.GLIOMA
    labels = np.frombuffer(mask, np.uint8).reshape(SHAPE)
    assert labels.sum() == 8 + 2 and set(np.unique(labels)) == {0, 1, 2}


def test_no_tumor_sends_no_label_map(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_analysis(monkeypatch, tumor=False)
    reply, mask = serve(request_bytes())[-1]
    assert reply.ok and reply.mask_bytes == 0 and mask == b""


def test_the_step_is_repeated_while_it_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_analysis(monkeypatch, wait=0.35)
    got = serve(request_bytes(), heartbeat_seconds=0.1)
    segmenting = [m for m in got[1:] if isinstance(m, Progress) and m.progress == "segmenting"]
    assert len(segmenting) >= 3  # once when it starts, then the heartbeat
    assert threading.active_count() >= 1


def test_models_that_cannot_load_give_the_reason_and_stop() -> None:
    def load() -> Any:
        raise ModelUnavailableError(UnavailableReason.CHECKSUM_MISMATCH, "nnunet3d-dataset501")

    out = io.BytesIO()
    inference3d_server.serve(load, io.BytesIO(request_bytes()), out)
    (length,) = struct.unpack(">I", out.getvalue()[:4])
    assert json.loads(out.getvalue()[4 : 4 + length]) == {
        "ready": False,
        "reason": "checksum_mismatch",
    }


def test_an_unexpected_error_while_loading_is_told() -> None:  # D238
    def load() -> Any:
        raise RuntimeError("DefaultCPUAllocator: not enough memory")

    (first,) = serve(b"", load)
    assert first["ready"] is False and first["reason"] == "load_failed"
    assert "not enough memory" in first["error"]["message"]


def test_a_gpu_that_was_asked_for_and_is_not_there_stops_the_process(  # D241
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    (first,) = serve(b"", options=predict.Options("cuda"))
    assert first == {"ready": False, "reason": "device_unavailable"}


@pytest.mark.parametrize(
    ("error", "reason"),
    [(MemoryError(), "out_of_memory"), (RuntimeError("CUDA out of memory"), "out_of_memory"),
     (RuntimeError("DefaultCPUAllocator: not enough memory: you tried"), "out_of_memory"),
     (BrainNotFoundError("the brain mask holds 12 mL"), "brain_not_found"),
     (ModelUnavailableError(UnavailableReason.NOT_CONFIGURED, "hd-bet"), "model_unavailable"),
     (ValueError("broken"), "failed")],
)  # fmt: skip
def test_a_failed_study_is_reported_and_the_process_goes_on(
    monkeypatch: pytest.MonkeyPatch, error: BaseException, reason: str
) -> None:
    calls = {"n": 0}

    def analyze_study(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        raise error

    monkeypatch.setattr(predict, "analyze_study", analyze_study)
    got = serve(request_bytes() + request_bytes())
    replies = [m for m in got[1:] if isinstance(m, tuple)]
    assert [r.reason for r, _ in replies] == [reason, reason] and calls["n"] == 2
    told = replies[0][0].error  # never thrown away again (D238)
    assert told.type == type(error).__name__ and told.message == str(error)
    assert "analyze_study" in told.where and told.free_mb


def test_what_is_told_about_an_error_holds_no_name_and_no_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def analyze_study(*args: Any, **kwargs: Any) -> Any:
        raise ValueError(r"bad header in 'Jane Synthetic' at C:\scans\Jane Synthetic\t1.nii.gz")

    monkeypatch.setattr(predict, "analyze_study", analyze_study)
    out = io.BytesIO()
    inference3d_server.serve(lambda: object(), io.BytesIO(request_bytes()), out)  # type: ignore[arg-type,return-value]
    assert b"bad header in" in out.getvalue()
    assert b"Jane" not in out.getvalue() and b"scans" not in out.getvalue()


@pytest.mark.parametrize(
    "header",
    [
        {"shape": [0, 5, 4]},
        {"shape": [2000, 5, 4]},
        {"shape": [1024, 1024, 1024]},  # more voxels than any upload may have
        {"affine": [1.0] * 15},
        {"affine": [float("nan")] * 16},
        {"orientation_known": "yes"},
        {"extra": 1},
    ],
)
def test_a_malformed_request_ends_the_process(header: dict[str, Any]) -> None:
    stream = io.BytesIO()
    base = {"shape": list(SHAPE), "affine": [0.0] * 16, "orientation_known": True}
    write_message(stream, {**base, **header})
    stream.seek(0)
    with pytest.raises(InferenceProtocolError):
        read_study_request(stream)


def _reply_stream(header: dict[str, Any], payload: bytes = b"") -> io.BytesIO:
    stream = io.BytesIO()
    write_message(stream, header, payload)
    stream.seek(0)
    return stream


@pytest.mark.parametrize(
    "header",
    [
        {"ok": True},  # no finding
        {"ok": False, "finding": {"is_brain_mri": False}, "details": {}},
        {"ok": False, "reason": "failed", "mask_bytes": 4},
        {"ok": False, "reason": "something else"},
        {"progress": "sleeping"},
        {"ok": True, "finding": {"is_brain_mri": "true"}, "details": {}},  # strict JSON
    ],
)
def test_untrusted_replies_are_refused(header: dict[str, Any]) -> None:
    with pytest.raises(InferenceProtocolError):
        read_study_message(_reply_stream(header, b"\0" * 4))


def test_a_reply_shorter_than_its_mask_is_refused() -> None:
    header = {"ok": True, "finding": {"is_brain_mri": False}, "details": {}, "mask_bytes": 10}
    with pytest.raises(InferenceProtocolError):
        read_study_message(_reply_stream(header, b"\0" * 4))


def test_a_good_reply_is_read() -> None:
    header = {"ok": True, "finding": {"is_brain_mri": False}, "details": {"a": 1}, "mask_bytes": 3}
    reply, mask = read_study_message(_reply_stream(header, b"\1\2\0"))
    assert isinstance(reply, StudyReply) and mask == b"\1\2\0"
