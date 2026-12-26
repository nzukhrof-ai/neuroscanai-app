"""The worker's inference process and its client (D152): started once, models loaded once,
answers checked, time limit, crashes and missing models handled, never a fallback.

Most tests use a torch-free stand-in process (tests/fake_inference_server.py), so they are quick.
One runs the real server code with random-weight models (tests/random_inference_server.py)."""

import dataclasses
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.inference.contract import Finding, TumorLabel
from app.worker.errors import ErrorCode
from app.worker.inference_client import (
    InferenceError,
    InferenceService,
    Study3dService,
    StudyVolumes,
)
from tests.test_real2d import TEST_EXPECTED, TEST_FILES, _write_models

BRIGHT = np.full((6, 9), 200, dtype=np.uint8)
DARK = np.zeros((6, 9), dtype=np.uint8)


def _fake(mode: str, **options: float) -> InferenceService:
    unused = Path("unused")
    return InferenceService(
        Path(mode), unused, unused, unused, module="tests.fake_inference_server", **options
    )


def first_finding() -> Finding:
    return Finding(is_brain_mri=True, label=TumorLabel.PITUITARY, confidence=0.8)


def test_one_process_answers_many_pictures() -> None:
    service = _fake("ready")
    try:
        assert service.start() is True
        first = service.analyze(BRIGHT)
        pid = service._process.pid if service._process else None
        second = service.analyze(DARK)
        assert service._process is not None and service._process.pid == pid  # the same process
    finally:
        service.close()
    assert first.model_name == "gate2-cls4-seg2d-crop-v1"
    assert first.finding == first_finding()
    assert first.details == {"rows": 6, "columns": 9}
    assert first.mask is not None and first.mask.shape == (6, 9)
    assert first.mask.sum() == 1 and first.mask[0, 1] == 1  # row by row
    assert second.mask is None
    assert second.finding == Finding(is_brain_mri=False)
    assert not service.running


def test_it_starts_on_the_first_picture_if_needed() -> None:
    service = _fake("ready")
    try:
        assert service.analyze(BRIGHT).finding == first_finding()
    finally:
        service.close()


@pytest.mark.parametrize("mode", ["unavailable", "bad_start"])
def test_missing_models_fail_every_2d_scan_and_retry_only_later(mode: str) -> None:
    service = _fake(mode, retry_after=3600)
    try:
        assert service.start() is False
        for _ in range(2):
            with pytest.raises(InferenceError) as caught:
                service.analyze(BRIGHT)
            assert caught.value.code is ErrorCode.MODEL_UNAVAILABLE
        assert not service.running  # not restarted inside the retry window
    finally:
        service.close()


def test_a_slow_start_counts_as_unavailable() -> None:
    service = _fake("slow_start", startup_timeout=2, retry_after=3600)
    try:
        assert service.start() is False
        assert not service.running
    finally:
        service.close()


def test_a_picture_that_takes_too_long_kills_the_process_and_the_next_starts_anew() -> None:
    service = _fake("slow", request_timeout=2)
    try:
        assert service.start() is True
        with pytest.raises(InferenceError) as caught:
            service.analyze(BRIGHT)
        assert caught.value.code is ErrorCode.TIMEOUT
        assert not service.running
    finally:
        service.close()
    # A new process for the next scan (this stand-in is slow again, so it times out again).
    with pytest.raises(InferenceError):
        service.analyze(BRIGHT)
    service.close()


def test_a_skull_stripped_picture_comes_back_as_a_refusal() -> None:
    service = _fake("refused")
    try:
        result = service.analyze(BRIGHT)
    finally:
        service.close()
    assert result.refusal is ErrorCode.SKULL_STRIPPED
    assert result.finding is None and result.mask is None
    assert result.details == {"rows": 6, "columns": 9}  # the scores, for the audit log


@pytest.mark.parametrize("mode", ["crash", "garbage", "not_ok", "no_mask", "bad_mask", "cut_mask"])
def test_a_broken_answer_fails_the_scan(mode: str) -> None:
    service = _fake(mode)
    try:
        assert service.start() is True
        with pytest.raises(InferenceError) as caught:
            service.analyze(BRIGHT)
        assert caught.value.code is ErrorCode.ANALYSIS_FAILED
    finally:
        service.close()


def test_a_picture_that_is_not_2d_uint8_is_refused_before_sending() -> None:
    service = _fake("ready")
    try:
        with pytest.raises(InferenceError):
            service.analyze(np.zeros((2, 2, 3), dtype=np.uint8))
        with pytest.raises(InferenceError):
            service.analyze(np.zeros((2, 2), dtype=np.float32))
    finally:
        service.close()


def test_the_real_server_code_with_random_weight_models(tmp_path: Path) -> None:
    """app.worker.inference_server.serve in its own process: real loader, checksums, preprocessing,
    ensemble and the protocol, with random weights (CI has no model files)."""
    paths, specs = _write_models(tmp_path)
    folders = (paths.gate_dir, paths.classifier_dir, paths.segmenter_file, paths.crop_dir)
    assert paths.gate_dir and paths.classifier_dir

    def plain(spec: object) -> dict[str, object]:
        raw: dict[str, Any] = dataclasses.asdict(spec)  # type: ignore[call-overload]
        raw["weights"] = [[w["relative"], w["sha256"]] for w in raw["weights"]]
        if raw["results"]:
            raw["results"] = [raw["results"]["relative"], raw["results"]["sha256"]]
        return raw

    (paths.gate_dir / "test_specs.json").write_text(
        json.dumps(
            {
                **{f.name: plain(getattr(specs, f.name)) for f in dataclasses.fields(specs)},
                "expected": dataclasses.asdict(TEST_EXPECTED),
            }
        )
    )
    service = InferenceService(*folders, module="tests.random_inference_server")
    picture = np.random.default_rng(5).integers(0, 256, (120, 90), dtype=np.uint8)
    try:
        assert service.start() is True
        first = service.analyze(picture)
        second = service.analyze(picture)
    finally:
        service.close()
    # The times of the steps (D221) are all that may differ.
    for result in (first, second):
        processing = result.details.pop("processing")
        assert isinstance(processing, dict) and processing["device"] == "cpu"
    assert first == second  # deterministic in one process
    files = first.details["files"]
    assert isinstance(files, list)
    assert [f["file"] for f in files] == TEST_FILES  # type: ignore[call-overload,index]
    gate = first.details["gate"]
    assert isinstance(gate, dict)
    assert gate["threshold"] == 0.9
    assert first.finding is not None
    assert first.finding.is_brain_mri == (gate["probability"] >= 0.9)  # type: ignore[operator]

    # The same server refuses a changed file: the worker gets "model not available".
    (paths.classifier_dir / "fold1" / "model.pt").write_bytes(b"changed")
    broken = InferenceService(*folders, module="tests.random_inference_server")
    try:
        assert broken.start() is False
        with pytest.raises(InferenceError) as caught:
            broken.analyze(picture)
        assert caught.value.code is ErrorCode.MODEL_UNAVAILABLE
    finally:
        broken.close()


def test_the_real_3d_process_starts_with_its_small_environment(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """It imports MONAI, which needs a user name on Windows (D195). Without model folders it must
    still get as far as saying so, instead of ending while it imports."""
    service = Study3dService(None, None)
    try:
        assert service.start() is False
    finally:
        service.close()
    assert "did not start properly" not in caplog.text
    assert "not_configured" in caplog.text


def test_room_is_made_before_the_3d_models_load(monkeypatch: pytest.MonkeyPatch) -> None:  # D196
    order: list[str] = []
    service = Study3dService(None, None, before_study=lambda: order.append("room"))

    def no_models() -> None:
        order.append("models")
        raise InferenceError(ErrorCode.MODEL_UNAVAILABLE)

    monkeypatch.setattr(service, "_ensure_running", no_models)
    voxel = b"\0" * 4
    volumes = StudyVolumes(voxel, voxel, (1, 1, 1), tuple(np.eye(4).ravel()), True)
    with pytest.raises(InferenceError):
        service.analyze_study(volumes, lambda step: None)
    assert order == ["room", "models"]
