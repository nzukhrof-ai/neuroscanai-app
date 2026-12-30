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

from app.core.memory import FreeMemory
from app.inference.contract import Finding, TumorLabel
from app.worker import inference_client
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


def _fake(mode: str, **options: Any) -> InferenceService:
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


def test_why_a_picture_failed_is_logged(caplog: pytest.LogCaptureFixture) -> None:  # D238
    for mode, words in (("told", "MemoryError at app/"), ("crash", "exit code 3")):
        service = _fake(mode)
        try:
            with pytest.raises(InferenceError):
                service.analyze(BRIGHT)
        finally:
            service.close()
        assert words in caplog.text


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

    # With the setting off nothing of D258 is in the answer.
    assert first.seen is None and "canonical" not in first.details

    # With it on: the same models on the same picture, the answer on the upload's own grid.
    robust = InferenceService(*folders, robust=True, module="tests.random_inference_server")
    try:
        assert robust.start() is True
        third = robust.analyze(picture)
    finally:
        robust.close()
    assert third.seen is not None and third.seen.dtype == np.uint8
    canonical = third.details["canonical"]
    assert isinstance(canonical, dict) and canonical["view"] in ("axial", "side", "front")
    assert third.mask is None or third.mask.shape == picture.shape
    assert third.details["files"] == files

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


def test_the_picture_the_models_saw_comes_with_the_answer_only_when_asked_for() -> None:
    unused = Path("unused")
    service = InferenceService(
        Path("ready"), unused, unused, unused, robust=True, module="tests.fake_inference_server"
    )
    try:
        result = service.analyze(BRIGHT)
        assert result.seen is not None and result.seen.tolist() == [[0, 1, 2], [3, 4, 5]]
        assert result.mask is not None and result.mask.shape == BRIGHT.shape
        service._robust = False  # an answer that was not asked for is refused
        with pytest.raises(InferenceError):
            service.analyze(BRIGHT)
    finally:
        service.close()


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


ONE_VOXEL = StudyVolumes(b"\0" * 4, b"\0" * 4, (1, 1, 1), tuple(np.eye(4).ravel()), True)
PLENTY, LITTLE = FreeMemory(20_000, 30_000), FreeMemory(500, 900)


def _fake_3d(mode: str, **options: Any) -> Study3dService:
    options.setdefault("memory", lambda: PLENTY)
    return Study3dService(Path(mode), None, module="tests.fake_inference3d_server", **options)


def test_room_is_made_before_the_3d_models_load(monkeypatch: pytest.MonkeyPatch) -> None:  # D196
    order: list[str] = []
    service = Study3dService(
        None, None, before_study=lambda: order.append("room"), memory=lambda: PLENTY
    )

    def no_models() -> None:
        order.append("models")
        raise InferenceError(ErrorCode.MODEL_UNAVAILABLE)

    monkeypatch.setattr(service, "_ensure_running", no_models)
    with pytest.raises(InferenceError):
        service.analyze_study(ONE_VOXEL, lambda step: None)
    assert order == ["room", "models"]


@pytest.mark.parametrize(
    ("mode", "code", "logged"),
    [
        ("no_memory", ErrorCode.NOT_ENOUGH_MEMORY, "not enough memory: you tried to allocate"),
        ("no_brain", ErrorCode.BRAIN_NOT_FOUND, "the brain mask holds 12 mL"),
        ("no_hdbet", ErrorCode.MODEL_UNAVAILABLE, "hd-bet: not_configured"),
        ("broken", ErrorCode.ANALYSIS_FAILED, "app/inference/real3d/predict.py:142 segment"),
        ("crash", ErrorCode.ANALYSIS_FAILED, "exit code 3"),
    ],
)
def test_a_failed_study_is_logged_with_its_reason(  # D238
    caplog: pytest.LogCaptureFixture, mode: str, code: ErrorCode, logged: str
) -> None:
    service = _fake_3d(mode)
    try:
        with pytest.raises(InferenceError) as caught:
            service.analyze_study(ONE_VOXEL, lambda step: None)
    finally:
        service.close()
    assert caught.value.code is code
    assert logged in caplog.text and "free memory" in caplog.text


def test_a_failed_start_is_logged_with_its_reason(caplog: pytest.LogCaptureFixture) -> None:
    service = _fake_3d("no_start")
    try:
        assert service.start() is False
    finally:
        service.close()
    assert "load_failed" in caplog.text and "The paging file is too small" in caplog.text


def test_too_little_memory_is_said_before_the_study_starts(  # D238
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(inference_client, "WAIT_FOR_MEMORY_SECONDS", 0.0)
    released: list[str] = []
    service = _fake_3d(
        "good", memory=lambda: LITTLE, before_study=lambda: released.append("report model")
    )
    with pytest.raises(InferenceError) as caught:
        service.analyze_study(ONE_VOXEL, lambda step: None)
    assert caught.value.code is ErrorCode.NOT_ENOUGH_MEMORY
    assert released == ["report model"] and not service.running
    assert "900 MB of memory free" in caplog.text


@pytest.mark.parametrize(
    ("answers", "released", "warned"),
    [([PLENTY], 0, False), ([LITTLE, PLENTY], 1, False), ([LITTLE], 1, True)],
)
def test_the_report_model_goes_before_a_file_is_read_when_memory_is_short(  # D255
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    answers: list[FreeMemory],
    released: int,
    warned: bool,
) -> None:
    monkeypatch.setattr(inference_client, "WAIT_FOR_MEMORY_SECONDS", 0.0)
    left, calls = list(answers), []
    service = _fake_3d(
        "good",
        memory=lambda: left.pop(0) if len(left) > 1 else left[0],
        before_study=lambda: calls.append(1),
    )
    service.make_room_to_read()  # never refuses
    assert len(calls) == released
    assert ("little memory to read an upload: 900 MB free" in caplog.text) is warned


def test_memory_that_comes_back_a_moment_later_is_waited_for() -> None:
    answers = [LITTLE, PLENTY]
    service = _fake_3d("good", memory=lambda: answers.pop(0) if len(answers) > 1 else answers[0])
    try:
        assert service.analyze_study(ONE_VOXEL, lambda step: None).finding.confidence == 0.9
    finally:
        service.close()


@pytest.mark.parametrize(
    ("mode", "memory", "turns"),
    [("good", PLENTY, 1), ("good", FreeMemory(1000, 20_000), 2),
     ("gpu_4gb", PLENTY, 2), ("gpu_12gb", PLENTY, 1), ("gpu_24gb", PLENTY, 1),
     ("gpu_12gb", FreeMemory(1000, 20_000), 2), ("gpu_16gb", FreeMemory(1000, 20_000), 1)],
)  # fmt: skip
def test_the_report_model_goes_only_when_there_is_no_room_for_both(  # D241
    mode: str, memory: FreeMemory, turns: int
) -> None:
    """The first study starts the process, so room is always made then."""
    released: list[int] = []
    service = _fake_3d(mode, memory=lambda: memory, before_study=lambda: released.append(1))
    try:
        for _ in range(2):
            service.analyze_study(ONE_VOXEL, lambda step: None)
        assert len(released) == turns
    finally:
        service.close()


@pytest.mark.parametrize(
    ("mode", "memory", "stays"),
    [
        ("good", PLENTY, True),
        ("good", LITTLE, False),
        ("gpu_4gb", PLENTY, False),
        ("gpu_12gb", LITTLE, False),
        ("gpu_16gb", LITTLE, True),
        ("gpu_24gb", LITTLE, True),
    ],
)
def test_the_3d_process_goes_before_a_report_when_memory_is_short(  # D238
    mode: str, memory: FreeMemory, stays: bool
) -> None:
    service = _fake_3d(mode)
    try:
        assert service.start() is True
        service._memory = lambda: memory
        service.close_if_short(6500)
        assert service.running is stays
    finally:
        service.close()


def test_a_gpu_process_has_no_address_space_limit() -> None:
    """CUDA reserves more address space than any useful limit (Linux, the rented server)."""
    assert Study3dService(None, None, device="cpu")._memory_limit is not None
    assert Study3dService(None, None, device="cuda")._memory_limit is None


def test_on_a_16_gb_card_both_models_stay_loaded(monkeypatch: pytest.MonkeyPatch) -> None:  # D257
    """Scan, report, scan, report: one process all the time, and the report model never sent away
    once the process runs, also when the computer's own memory is short."""
    released: list[int] = []
    service = _fake_3d("gpu_16gb", before_study=lambda: released.append(1))
    monkeypatch.setattr(inference_client, "WAIT_FOR_MEMORY_SECONDS", 0.0)
    try:
        assert service.start() is True
        process = service._process
        service._memory = lambda: FreeMemory(1000, 20_000)
        for _ in range(2):
            service.make_room_to_read()
            service.analyze_study(ONE_VOXEL, lambda step: None)
            service.close_if_short(6500)
        service._memory = lambda: LITTLE
        service.make_room_to_read()
        assert service._process is process and service.running
        assert released == []
    finally:
        service.close()
