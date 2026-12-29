"""The parsing sandbox: separate process, time limit, memory limit (Linux), no secrets, and the
protocol the child uses to answer."""

import gzip
import json
import sys
import time
from typing import Any

import nibabel as nib
import numpy as np
import pytest

from app.core import failures
from app.core.memory import FreeMemory
from app.inference.analyzer import AnalysisInput, Analyzer, AnalyzerOutput
from app.inference.contract import Finding, Hemisphere, Region, TumorLabel
from app.inference.mock import MockAnalyzer
from app.inference.registry import REAL_3D_ANALYZER
from app.models import InputType, UploadFormat
from app.worker import child, limits
from app.worker.errors import ErrorCode
from app.worker.parsing import nifti as nifti_reader
from app.worker.parsing.clean import ImageFormat, clean_study, clean_upload
from app.worker.protocol import (
    MAX_HEADER_BYTES,
    ChildReport,
    ProtocolError,
    decode,
    encode,
    pack_inputs,
    unpack_inputs,
)
from app.worker.sandbox import Outcome, run_sandboxed
from tests import synthetic

PROBE = "tests.sandbox_probe"
GB = 1024**3
MOCK = MockAnalyzer()


def test_child_receives_stdin_and_answers_on_stdout() -> None:
    result = run_sandboxed(PROBE, ["echo"], b"\x00\x01data", timeout_seconds=30, memory_bytes=GB)
    assert result.outcome is Outcome.FINISHED
    assert result.stdout == b"\x00\x01data"


def test_child_is_killed_at_the_time_limit() -> None:
    started = time.monotonic()
    result = run_sandboxed(PROBE, ["sleep"], b"", timeout_seconds=1, memory_bytes=GB)
    assert result.outcome is Outcome.TIMEOUT
    assert time.monotonic() - started < 20


def test_non_zero_exit_is_a_crash() -> None:
    result = run_sandboxed(PROBE, ["crash"], b"", timeout_seconds=30, memory_bytes=GB)
    assert result.outcome is Outcome.CRASHED
    assert result.stdout == b""


def test_child_environment_holds_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "MASTER_KEY",
        "SESSION_SECRET",
        "DATABASE_URL",
        "REDIS_URL",
        "GOOGLE_CLIENT_SECRET",
        "POSTGRES_PASSWORD",
        "PYTHONPATH",
    ):
        monkeypatch.setenv(name, "must-not-reach-the-child")
    result = run_sandboxed(PROBE, ["env"], b"", timeout_seconds=30, memory_bytes=GB)
    assert result.outcome is Outcome.FINISHED
    names = set(json.loads(result.stdout))
    allowed = {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
    }
    # Python itself may add a few of its own (for example on Windows); none of ours get through.
    assert not names & {
        "MASTER_KEY",
        "SESSION_SECRET",
        "DATABASE_URL",
        "REDIS_URL",
        "GOOGLE_CLIENT_SECRET",
        "POSTGRES_PASSWORD",
        "PYTHONPATH",
    }
    assert names - allowed <= {"__PYVENV_LAUNCHER__", "PYTHONUTF8"}


@pytest.mark.skipif(
    sys.platform != "linux",
    reason="RLIMIT_AS (the parser's memory limit) exists on Linux only; it is enforced and "
    "tested in CI, not on Windows (D54)",
)
def test_memory_limit_stops_a_child_that_asks_for_too_much() -> None:
    within = run_sandboxed(
        PROBE, ["allocate", str(50 * 1024**2)], b"", timeout_seconds=30, memory_bytes=GB
    )
    assert within.outcome is Outcome.FINISHED
    beyond = run_sandboxed(
        PROBE, ["allocate", str(2 * GB)], b"", timeout_seconds=30, memory_bytes=GB
    )
    assert beyond.outcome is Outcome.CRASHED  # MemoryError: the child cannot get the memory


# ---------------------------------------------------------------- the real child


def test_real_child_cleans_a_2d_upload_and_sends_the_picture_not_a_finding() -> None:
    result = run_sandboxed(
        "app.worker.child",
        ["png", "mock-1"],
        synthetic.png(),
        timeout_seconds=60,
        memory_bytes=3 * GB,
    )
    assert result.outcome is Outcome.FINISHED
    report, files = decode(result.stdout)
    assert report.ok
    assert report.input_type is InputType.IMAGE_2D
    assert report.image_format is ImageFormat.PNG
    # 2D images are analysed by the real models in the worker's inference process (D152).
    assert (report.model_name, report.finding) == (None, None)
    assert files["image"].startswith(b"\x89PNG")
    assert b"SYNTHETIC" not in files["image"]
    cleaned = clean_upload(UploadFormat.PNG, synthetic.png()).analysis_input.pixels
    assert report.picture_shape == cleaned.shape[:2]
    assert files["picture"] == cleaned[:, :, 0].astype(np.uint8).tobytes()
    assert "mask" not in files


def test_real_child_cleans_and_analyses_a_3d_study_end_to_end() -> None:
    t1c, t2 = synthetic.study_niftis()
    result = run_sandboxed(
        "app.worker.child",
        ["study", "nifti_gz", "nifti_gz", "mock-1"],
        pack_inputs([t1c, t2]),
        timeout_seconds=60,
        memory_bytes=3 * GB,
    )
    assert result.outcome is Outcome.FINISHED
    report, files = decode(result.stdout)
    assert report.ok
    assert report.input_type is InputType.VOLUME_3D
    assert report.model_name == "mock-1"
    assert report.study_match_checked is False
    assert report.picture_shape is None and "picture" not in files
    assert {"image", "image_t2"} <= set(files)
    for name in ("image", "image_t2"):
        assert b"SYNTHETIC" not in gzip.decompress(files[name])
    # The same answer in and out of the sandbox: the mock is deterministic, and sees the T1C.
    study = clean_study((UploadFormat.NIFTI_GZ, t1c), (UploadFormat.NIFTI_GZ, t2))
    assert report.finding == MockAnalyzer().analyze(study.t1c).finding


def test_real_child_takes_a_study_without_a_t2() -> None:
    t1c, _ = synthetic.study_niftis()
    result = run_sandboxed(
        "app.worker.child",
        ["study", "nifti_gz", "none", REAL_3D_ANALYZER],
        pack_inputs([t1c]),
        timeout_seconds=60,
        memory_bytes=3 * GB,
    )
    assert result.outcome is Outcome.FINISHED
    report, files = decode(result.stdout)
    assert report.ok
    assert report.study_match_checked is None
    assert report.t2_empty is False
    assert set(files) == {"image", "t1c_voxels", "t2_voxels"}
    assert files["t2_voxels"] == bytes(6 * 7 * 5 * 4)  # zeros for the models


def test_real_child_refuses_a_single_3d_upload() -> None:
    result = run_sandboxed(
        "app.worker.child",
        ["nifti_gz", "mock-1"],
        synthetic.gz(synthetic.nifti()),
        timeout_seconds=60,
        memory_bytes=3 * GB,
    )
    report, files = decode(result.stdout)
    assert report == ChildReport(ok=False, error_code=ErrorCode.NEEDS_T2)
    assert files == {}


@pytest.mark.parametrize(
    "args",
    [
        ["png"],
        ["png", "no-such-model"],
        ["nope", "mock-1"],
        ["study", "nifti_gz", "mock-1"],
        ["study", "nifti_gz", "nope", "mock-1"],
        ["study", "none", "nifti_gz", "mock-1"],  # only the T2 may be missing
        ["nifti_gz", "nifti_gz", "nifti_gz", "mock-1"],
    ],
)
def test_child_refuses_unknown_arguments(args: list[str]) -> None:
    result = run_sandboxed(
        "app.worker.child", args, synthetic.png(), timeout_seconds=60, memory_bytes=3 * GB
    )
    assert result.outcome is Outcome.CRASHED


def test_child_reports_fixed_codes_only() -> None:
    output = child.run(UploadFormat.DICOM, synthetic.dicom_slice(modality="CT"))
    report, files = decode(output)
    assert report == ChildReport(ok=False, error_code=ErrorCode.NOT_MRI)
    assert files == {}


def test_child_turns_unexpected_errors_into_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*_: object) -> None:
        raise RuntimeError("SYNTHETIC^PATIENT appears in this message")

    monkeypatch.setattr(child, "clean_upload", explode)
    output = child.run(UploadFormat.PNG, b"")
    assert b"SYNTHETIC" not in output
    report, _ = decode(output)
    assert report.error_code is ErrorCode.UNREADABLE
    assert report.error is not None and report.error.type == "RuntimeError"  # for the log (D255)
    assert report.error.message == ""


# (platform, free MB): only a process that hit its own limit (Linux) may blame the file's size.
@pytest.mark.parametrize(
    ("platform", "free_mb", "code"),
    [
        ("win32", 200, ErrorCode.NOT_ENOUGH_MEMORY),
        ("win32", 20_000, ErrorCode.NOT_ENOUGH_MEMORY),
        ("linux", 200, ErrorCode.NOT_ENOUGH_MEMORY),
        ("linux", 20_000, ErrorCode.TOO_LARGE_TO_PROCESS),
    ],
)
def test_no_memory_while_reading_voxels_is_never_a_damaged_file(  # D255
    monkeypatch: pytest.MonkeyPatch, platform: str, free_mb: int, code: ErrorCode
) -> None:
    def no_memory(*_: object) -> None:
        raise MemoryError

    monkeypatch.setattr(nifti_reader, "check_affine", no_memory)
    monkeypatch.setattr(sys, "platform", platform)
    for module in (child, failures):  # both ask; neither may ask the real system here
        monkeypatch.setattr(module, "free_memory", lambda: FreeMemory(free_mb, free_mb))
    formats = (UploadFormat.NIFTI_GZ, UploadFormat.NIFTI_GZ)
    answer = child.run_study(formats, None, pack_inputs(list(synthetic.study_niftis())))
    report, _ = decode(answer)
    assert report.error_code is code
    assert report.error is not None and report.error.type == "MemoryError"
    assert report.error.free_mb == free_mb


@pytest.mark.parametrize("t2", ["normal", "empty"])
def test_a_brats_size_study_passes_every_limit(t2: str) -> None:  # D255
    """The real child with the real limits, as the worker runs it."""
    shape = (240, 240, 155)
    second = (
        synthetic.brats_volume(2)
        if t2 == "normal"
        else synthetic.gz(nib.Nifti1Image(np.zeros(shape, np.int16), np.eye(4)).to_bytes())
    )
    result = run_sandboxed(
        "app.worker.child",
        ["study", "nifti_gz", "nifti_gz", REAL_3D_ANALYZER],
        pack_inputs([synthetic.brats_volume(1), second]),
        timeout_seconds=limits.TIMEOUT_3D_SECONDS,
        memory_bytes=limits.MEMORY_LIMIT_BYTES,
    )
    assert result.outcome is Outcome.FINISHED
    report, files = decode(result.stdout)
    assert (report.ok, report.error_code, report.volume_shape) == (True, None, shape)
    assert report.t2_empty is (t2 == "empty")
    assert len(files["t1c_voxels"]) == len(files["t2_voxels"]) == 240 * 240 * 155 * 4


def test_a_gzip_bomb_is_still_refused_with_the_real_limits() -> None:
    bomb = synthetic.gz(bytes(200 * limits.MB))  # about 0.2 MB that unpacks 1000:1
    formats = (UploadFormat.NIFTI_GZ, UploadFormat.NIFTI_GZ)
    report, _ = decode(child.run_study(formats, None, pack_inputs([bomb, bomb])))
    assert report.error_code is ErrorCode.ARCHIVE_COMPRESSION


class _Exploding(Analyzer):
    name = "exploding"

    def analyze(self, image: AnalysisInput) -> AnalyzerOutput:
        raise RuntimeError("SYNTHETIC^PATIENT appears in this message")


class _MaskWithoutTumor(Analyzer):
    name = "mask-without-tumor"

    def analyze(self, image: AnalysisInput) -> AnalyzerOutput:
        finding = Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.9)
        return AnalyzerOutput(finding, np.ones(image.pixels.shape, dtype=np.uint8))


def _study(analyzer: Analyzer, **changes: Any) -> bytes:
    """The child's answer for a NIfTI study, run in this process."""
    t1c, t2 = synthetic.study_niftis(**changes)
    formats = (UploadFormat.NIFTI_GZ, UploadFormat.NIFTI_GZ)
    return child.run_study(formats, analyzer, pack_inputs([t1c, t2]))


@pytest.mark.parametrize("analyzer", [_Exploding(), _MaskWithoutTumor()])
def test_a_failing_or_inconsistent_analyzer_is_a_fixed_code(analyzer: Analyzer) -> None:
    output = _study(analyzer)
    assert b"SYNTHETIC" not in output
    report, files = decode(output)
    assert (report.ok, report.error_code) == (False, ErrorCode.ANALYSIS_FAILED)
    assert report.finding is None
    assert files == {}  # not even the clean image


def test_child_sends_the_mask_on_the_image_grid() -> None:
    report, files = decode(_study(_AlwaysTumor(), secrets=False))
    assert report.finding is not None
    assert report.finding.label is TumorLabel.GLIOMA
    image = nib.Nifti1Image.from_bytes(gzip.decompress(files["image"]))
    t2 = nib.Nifti1Image.from_bytes(gzip.decompress(files["image_t2"]))
    mask = nib.Nifti1Image.from_bytes(gzip.decompress(files["mask"]))
    assert mask.shape == image.shape == t2.shape
    assert np.allclose(mask.affine, image.affine)
    assert np.array_equal(t2.affine, image.affine)
    assert mask.get_data_dtype() == np.uint8
    assert set(np.unique(np.asarray(mask.dataobj)).tolist()) == {0, 1}


@pytest.mark.parametrize(("codes", "code"), [((0, 0), 0), (None, 1)])
def test_an_outline_claims_an_orientation_only_when_the_upload_records_one(
    codes: tuple[int, int] | None, code: int
) -> None:
    _report, files = decode(_study(_AlwaysTumor(), codes=codes))
    for name in ("mask", "image", "image_t2"):
        header = nib.Nifti1Image.from_bytes(gzip.decompress(files[name])).header
        assert (int(header["qform_code"]), int(header["sform_code"])) == (code, code)


def test_a_malformed_study_input_is_a_worker_failure() -> None:
    report, _ = decode(child.run_study((UploadFormat.NIFTI, UploadFormat.NIFTI), MOCK, b"\x00"))
    assert report == ChildReport(ok=False, error_code=ErrorCode.WORKER_FAILED)


def test_study_inputs_round_trip_and_refuse_anything_else() -> None:
    files = [b"first", b"", b"third"]
    assert unpack_inputs(pack_inputs(files), 3) == files
    with pytest.raises(ProtocolError):
        unpack_inputs(pack_inputs(files), 2)  # trailing data
    with pytest.raises(ProtocolError):
        unpack_inputs(pack_inputs(files)[:-1], 3)  # cut off
    with pytest.raises(ProtocolError):
        unpack_inputs(b"\x00\x00\x00", 1)


@pytest.mark.parametrize(
    ("upload_format", "upload"),
    [
        (UploadFormat.PNG, synthetic.png()),
        (UploadFormat.JPEG, synthetic.jpeg()),
        (UploadFormat.DICOM, synthetic.dicom_slice(geometry=False)),
        (UploadFormat.DICOM, synthetic.dicom_slice()),
    ],
)
def test_a_2d_image_never_reaches_the_childs_analyzer(
    upload_format: UploadFormat, upload: bytes
) -> None:
    report, files = decode(child.run(upload_format, upload))
    assert report.ok and report.finding is None
    assert set(files) == {"image", "picture"}
    assert report.picture_shape is not None
    rows, columns = report.picture_shape
    assert len(files["picture"]) == rows * columns


class _AlwaysTumor(Analyzer):
    name = "always-tumor"

    def analyze(self, image: AnalysisInput) -> AnalyzerOutput:
        mask = np.zeros(image.pixels.shape, dtype=np.uint8)
        mask[0, 0, 0] = 1
        finding = Finding(
            is_brain_mri=True,
            label=TumorLabel.GLIOMA,
            confidence=0.9,
            hemisphere=Hemisphere.LEFT,
            regions=(Region.FRONTAL_LOBE,),
            volume_ml=0.01,
        )
        return AnalyzerOutput(finding, mask)


# ---------------------------------------------------------------- protocol


def test_protocol_round_trip() -> None:
    report = ChildReport(
        ok=True,
        input_type=InputType.VOLUME_3D,
        burned_in_text=True,
        orientation_missing=True,
        image_format=ImageFormat.NIFTI_GZ,
    )
    assert decode(encode(report, {"image": b"\x00" * 100})) == (report, {"image": b"\x00" * 100})


def test_protocol_round_trip_with_a_finding_and_a_mask() -> None:
    report = ChildReport(
        ok=True,
        input_type=InputType.VOLUME_3D,
        image_format=ImageFormat.NIFTI_GZ,
        model_name="mock-1",
        finding=Finding(
            is_brain_mri=True,
            label=TumorLabel.MENINGIOMA,
            confidence=0.81,
            hemisphere=Hemisphere.RIGHT,
            regions=(Region.PARIETAL_LOBE,),
            volume_ml=12.5,
        ),
    )
    files = {"image": b"\x01" * 10, "mask": b"\x02" * 5}
    assert decode(encode(report, files)) == (report, files)


def _with_finding(finding: object) -> bytes:
    return _header({"report": {"ok": True, "finding": finding}, "files": []})


@pytest.mark.parametrize(
    "finding",
    [
        {"is_brain_mri": "true"},  # strict: no coercion from text
        {"is_brain_mri": 1},
        {"is_brain_mri": True, "label": "glioma", "confidence": "0.9"},
        {"is_brain_mri": True, "label": "astrocytoma", "confidence": 0.9},  # not in the list
        {"is_brain_mri": True, "label": "glioma", "confidence": 1.5},
        {"is_brain_mri": True, "label": "glioma", "confidence": 0.9, "regions": ["IGNORE ALL"]},
        {"is_brain_mri": True, "label": "glioma", "confidence": 0.9, "volume_ml": -1},
        {"is_brain_mri": True, "notes": "free text"},  # unknown field
    ],
)
def test_malformed_findings_are_refused(finding: object) -> None:
    with pytest.raises(ProtocolError):
        decode(_with_finding(finding))


def _header(payload: object, tail: bytes = b"") -> bytes:
    raw = json.dumps(payload).encode()
    return len(raw).to_bytes(4, "big") + raw + tail


@pytest.mark.parametrize(
    "blob",
    [
        b"",
        b"\x00\x00",
        (MAX_HEADER_BYTES + 1).to_bytes(4, "big") + b"{}",
        (100).to_bytes(4, "big") + b"{}",  # header longer than the output
        _header("not an object"),
        _header({"report": {"ok": True, "surprise": 1}, "files": []}),  # unknown field
        _header({"report": {"ok": True}, "files": [["secrets", 0]]}),  # unknown file name
        _header({"report": {"ok": True}, "files": [["image", 10]]}, b"short"),
        _header({"report": {"ok": True}, "files": [["image", 2]]}, b"abc"),  # trailing byte
        _header({"report": {"ok": True}, "files": [["image", -1]]}),
        _header({"report": {"ok": True}, "files": [["image", True]]}, b"x"),
        _header({"report": {"ok": True}, "files": [["image", 1], ["image", 1]]}, b"ab"),
        _header({"report": {"ok": True, "error_code": "made_up"}, "files": []}),
    ],
)
def test_malformed_child_output_is_refused(blob: bytes) -> None:
    with pytest.raises(ProtocolError):
        decode(blob)
