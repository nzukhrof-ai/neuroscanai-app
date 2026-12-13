"""The parsing sandbox: separate process, time limit, memory limit (Linux), no secrets, and the
protocol the child uses to answer."""

import json
import sys
import time

import pytest

from app.models import InputType, UploadFormat
from app.worker import child
from app.worker.errors import ErrorCode
from app.worker.parsing.clean import ImageFormat
from app.worker.protocol import MAX_HEADER_BYTES, ChildReport, ProtocolError, decode, encode
from app.worker.sandbox import Outcome, run_sandboxed
from tests import synthetic

PROBE = "tests.sandbox_probe"
GB = 1024**3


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


def test_real_child_cleans_an_upload_end_to_end() -> None:
    result = run_sandboxed(
        "app.worker.child", ["png"], synthetic.png(), timeout_seconds=60, memory_bytes=3 * GB
    )
    assert result.outcome is Outcome.FINISHED
    report, files = decode(result.stdout)
    assert report.ok
    assert report.input_type is InputType.IMAGE_2D
    assert report.image_format is ImageFormat.PNG
    assert files["image"].startswith(b"\x89PNG")
    assert b"SYNTHETIC" not in files["image"]


def test_child_reports_fixed_codes_only() -> None:
    report, files = decode(child.run(UploadFormat.DICOM, synthetic.dicom_slice(modality="CT")))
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

    def no_memory(*_: object) -> None:
        raise MemoryError

    monkeypatch.setattr(child, "clean_upload", no_memory)
    report, _ = decode(child.run(UploadFormat.PNG, b""))
    assert report.error_code is ErrorCode.TOO_LARGE_TO_PROCESS


# ---------------------------------------------------------------- protocol


def test_protocol_round_trip() -> None:
    report = ChildReport(
        ok=True,
        input_type=InputType.VOLUME_3D,
        burned_in_text=True,
        image_format=ImageFormat.NIFTI_GZ,
    )
    assert decode(encode(report, {"image": b"\x00" * 100})) == (report, {"image": b"\x00" * 100})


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
