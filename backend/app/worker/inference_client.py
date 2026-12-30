"""The worker's side of its inference process (app/worker/inference_server.py, D152).

One process per worker, started when the worker starts and kept running, so the models are loaded
once. It gets the same treatment as the parsing child (app/worker/sandbox.py): this project's own
interpreter with -E -s, a fixed argument list (no shell), a minimal environment without secrets,
stderr discarded, and on Linux an address-space limit and no core dumps.

- Startup is given STARTUP_TIMEOUT_SECONDS (importing torch takes 20 s or more on Windows).
- If the models cannot be loaded (setting empty, file missing, wrong checksum, broken file), every
  2D scan fails with `model_unavailable` until a new attempt succeeds; a new attempt is made at most
  every RETRY_AFTER_SECONDS. There is never a fallback to the mock.
- Each picture is given REQUEST_TIMEOUT_SECONDS. A process that runs over, crashes or answers
  nonsense is killed; the scan fails, and the next scan starts a new process.

The time limit uses a helper thread that lives only while one request is answered, so no thread
is running when the worker starts the parsing child (its preexec_fn needs a single thread).

3D studies (D178) have their own process (app/worker/inference3d_server.py, Study3dService), started
on the first study and kept running, with the same treatment. A study runs for minutes on a CPU, so
instead of one time limit the process repeats its current step about every 30 s; the worker gives
each message MESSAGE_GAP_3D_SECONDS and the whole study REQUEST_TIMEOUT_3D_SECONDS, and passes each
step on (the page shows it; it also tells the stale-scan sweep the scan is alive).

A failure is always logged with its reason (D238): what the process says went wrong (cleaned, no
text of a file), or its exit code when it died, and how much memory was free.
"""

import contextlib
import logging
import subprocess  # nosec B404  # fixed argument list, no shell; see InferenceService._spawn
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Protocol, TypeVar, cast

import numpy as np
import numpy.typing as npt
from pydantic import JsonValue

from app.core.memory import BOTH_STAY_GPU_MB, FreeMemory, free_memory
from app.inference.contract import Finding, TumorLabel
from app.inference.real2d.manifest import ANALYZER_NAME
from app.inference.real3d.manifest import ANALYZER_NAME as ANALYZER_3D_NAME
from app.worker.errors import ErrorCode
from app.worker.inference3d_protocol import Progress, StudyReply, read_study_message
from app.worker.inference_protocol import (
    InferenceProtocolError,
    read_ready,
    read_reply,
    write_message,
)
from app.worker.inference_server import ROBUST
from app.worker.limits import GB, READ_NEEDS_MB
from app.worker.sandbox import BACKEND_DIR, _linux_limits, minimal_env

logger = logging.getLogger(__name__)

SERVER_MODULE = "app.worker.inference_server"
STARTUP_TIMEOUT_SECONDS = 600.0
REQUEST_TIMEOUT_SECONDS = 60.0
RETRY_AFTER_SECONDS = 60.0
MEMORY_LIMIT_BYTES = 8 * GB  # Linux only; torch reserves much more address space than it uses
THREADS = "4"  # app.worker.inference_server.INFERENCE_THREADS, before torch is imported

SERVER_3D_MODULE = "app.worker.inference3d_server"
MESSAGE_GAP_3D_SECONDS = 180.0  # the process repeats its step every 30 s
REQUEST_TIMEOUT_3D_SECONDS = 45 * 60.0  # setting B takes about 6 min on this laptop's CPU (D174)
MEMORY_LIMIT_3D_BYTES = 16 * GB  # Linux only; peak use 4.9 GB, raw scans 5.4 GB (D238)

# What must still be free before a study starts: the process with its models and a study took up to
# 4850 MB (Windows, 28 December 2026); about 1500 MB of that are there once the models are loaded.
STUDY_NEEDS_MB = 5000
STUDY_NEEDS_LOADED_MB = 3500
WAIT_FOR_MEMORY_SECONDS = 20.0  # Ollama gives its memory back a moment after it says so
# A GPU with less than this has no room for the outline models and the report model together.
SHARED_GPU_MB = 12_000

T = TypeVar("T")


class InferenceError(Exception):
    """The 2D analysis did not give a result; `code` is the scan's error code."""

    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code.value)
        self.code = code


@dataclass(frozen=True)
class TwoDResult:
    """Either a finding or a refusal, never both (D188)."""

    model_name: str
    finding: Finding | None
    details: dict[str, JsonValue]
    # 0/1 on the picture's grid; exactly for a tumor whose type is given (D186).
    mask: npt.NDArray[np.uint8] | None = None
    refusal: ErrorCode | None = None
    # The picture as the models saw it; only with ROBUST_2D_PREPROCESS=on (D258).
    seen: npt.NDArray[np.uint8] | None = None


class TwoDAnalysis(Protocol):
    """What the worker needs for a 2D image. InferenceService is the real one; tests use fakes."""

    def analyze(self, picture: npt.NDArray[np.uint8]) -> TwoDResult: ...


class _TimeoutError(Exception):
    pass


def model_env() -> dict[str, str]:
    """No secrets, as for the parsing child. MONAI (3D) asks for a user name when it is imported,
    and on Windows it fails without this variable; the name itself means nothing (D195)."""
    return {
        **minimal_env(),
        "OMP_NUM_THREADS": THREADS,
        "MKL_NUM_THREADS": THREADS,
        "USERNAME": "inference",
    }


class _ModelProcess:
    """Starting, stopping and timing one long-lived model process (2D or 3D)."""

    _label = "2D models"
    _memory_limit: int | None = MEMORY_LIMIT_BYTES

    def __init__(
        self,
        model_paths: tuple[Path | None, ...],
        *,
        options: tuple[str, ...] = (),
        module: str,
        startup_timeout: float,
        retry_after: float,
    ) -> None:
        self._args = [*(str(path or "") for path in model_paths), *options]
        self.gpu_mb: int | None = None  # of the GPU the running process uses
        self._module = module
        self._startup_timeout = startup_timeout
        self._retry_after = retry_after
        self._process: subprocess.Popen[bytes] | None = None
        self._failed_at: float | None = None  # monotonic time of the last failed start

    # ---------- lifecycle ----------

    def _spawn(self) -> subprocess.Popen[bytes]:
        env = model_env()
        limited = sys.platform == "linux" and self._memory_limit is not None
        preexec = _linux_limits(self._memory_limit or 0) if limited else None
        return subprocess.Popen(  # noqa: S603  # nosec B603  # fixed list, no shell
            [sys.executable, "-E", "-s", "-m", self._module, *self._args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=BACKEND_DIR,
            env=env,
            preexec_fn=preexec,  # safe here: no other thread runs while it is started
        )

    def start(self) -> bool:
        """Start the process and wait until the models are loaded. True when ready."""
        self.close()
        try:
            process = self._spawn()
        except OSError:
            logger.error("%s: the inference process could not be started", self._label)
            self._failed_at = time.monotonic()
            return False
        self._process = process
        try:
            ready = self._timed(lambda: read_ready(self._stdout()), self._startup_timeout)
        except (_TimeoutError, InferenceProtocolError):
            logger.error("%s: the process did not start properly; %s", self._label, self._end())
            self._give_up()
            return False
        if not ready.ready:
            logger.error(
                "%s not available (%s); those scans fail until this is fixed",
                self._label,
                ready.reason,
            )
            if ready.error is not None:
                logger.error("%s: %s", self._label, ready.error)
            self._give_up()
            return False
        self._failed_at = None
        self.gpu_mb = ready.gpu_mb
        where = "CPU" if self.gpu_mb is None else f"GPU with {self.gpu_mb} MB"
        logger.info("%s loaded (%s)", self._label, where)
        return True

    def close(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        if process.stdin:
            process.stdin.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        if process.stdout:
            process.stdout.close()

    def _end(self) -> str:
        """How a process that stopped answering ended, for the log. A process that the system ends
        for lack of memory says nothing itself."""
        code = None
        if self._process is not None:
            with contextlib.suppress(subprocess.TimeoutExpired):  # still running
                code = self._process.wait(timeout=2)
        free = free_memory().allocatable_mb
        ended = "still running" if code is None else f"exit code {code}"
        return f"{ended}, free memory {'unknown' if free is None else f'{free} MB'}"

    def _give_up(self) -> None:
        self._kill()
        self._failed_at = time.monotonic()

    def _kill(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        process.kill()
        process.wait()
        for stream in (process.stdin, process.stdout):
            if stream:
                stream.close()

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    # ---------- requests ----------

    def _stdout(self) -> IO[bytes]:
        if self._process is None or self._process.stdout is None:
            raise InferenceError(ErrorCode.WORKER_FAILED)
        return self._process.stdout

    def _stdin(self) -> IO[bytes]:
        if self._process is None or self._process.stdin is None:
            raise InferenceError(ErrorCode.WORKER_FAILED)
        return self._process.stdin

    def _timed(self, work: Callable[[], T], timeout: float) -> T:
        """Run `work` (blocking pipe I/O) with a time limit. On timeout the process is killed,
        which ends the blocked read, and the helper thread is joined before returning."""
        box: dict[str, Any] = {}

        def run() -> None:
            try:
                box["value"] = work()
            except BaseException as exc:  # handed to the caller below
                box["error"] = exc

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(timeout)
        if thread.is_alive():
            self._kill()
            thread.join()
            raise _TimeoutError
        if "error" in box:
            raise box["error"]
        return cast(T, box["value"])

    def _ensure_running(self) -> None:
        if not self.running:
            recently_failed = (
                self._failed_at is not None
                and time.monotonic() - self._failed_at < self._retry_after
            )
            if recently_failed or not self.start():
                raise InferenceError(ErrorCode.MODEL_UNAVAILABLE)


class InferenceService(_ModelProcess):
    """The 2D models: gatekeeper, tumor or not, outline, type (D152, D185)."""

    def __init__(
        self,
        gate_dir: Path | None,
        classifier_dir: Path | None,
        segmenter_file: Path | None,
        crop_dir: Path | None,
        *,
        robust: bool = False,
        module: str = SERVER_MODULE,
        startup_timeout: float = STARTUP_TIMEOUT_SECONDS,
        request_timeout: float = REQUEST_TIMEOUT_SECONDS,
        retry_after: float = RETRY_AFTER_SECONDS,
    ) -> None:
        super().__init__(
            (gate_dir, classifier_dir, segmenter_file, crop_dir),
            options=(ROBUST,) if robust else (),
            module=module,
            startup_timeout=startup_timeout,
            retry_after=retry_after,
        )
        self._request_timeout = request_timeout
        self._robust = robust

    def analyze(self, picture: npt.NDArray[np.uint8]) -> TwoDResult:
        if picture.ndim != 2 or picture.dtype != np.uint8:
            raise InferenceError(ErrorCode.ANALYSIS_FAILED)
        self._ensure_running()
        rows, columns = picture.shape

        def exchange() -> Any:
            write_message(
                self._stdin(),
                {"rows": rows, "columns": columns},
                np.ascontiguousarray(picture).tobytes(),
            )
            return read_reply(self._stdout())

        try:
            reply, mask_bytes, seen_bytes = self._timed(exchange, self._request_timeout)
        except _TimeoutError:
            logger.warning("2D models: a picture took longer than %s s", self._request_timeout)
            raise InferenceError(ErrorCode.TIMEOUT) from None
        except (InferenceProtocolError, OSError, ValueError):
            logger.warning("2D models: the process stopped or answered nonsense; %s", self._end())
            self._kill()
            raise InferenceError(ErrorCode.ANALYSIS_FAILED) from None
        if not reply.ok or reply.details is None:
            logger.error("2D models: a picture failed: %s", reply.error or "no reason given")
            raise InferenceError(ErrorCode.ANALYSIS_FAILED)
        if self._robust != (reply.seen is not None):
            raise InferenceError(ErrorCode.ANALYSIS_FAILED)
        seen = np.frombuffer(seen_bytes, np.uint8).reshape(reply.seen) if reply.seen else None
        if reply.refusal is not None:
            refusal = ErrorCode(reply.refusal)
            return TwoDResult(ANALYZER_NAME, None, reply.details, refusal=refusal, seen=seen)
        mask = _mask_2d(reply.finding, mask_bytes, rows, columns)
        return TwoDResult(ANALYZER_NAME, reply.finding, reply.details, mask=mask, seen=seen)


def _mask_2d(
    finding: Finding | None, mask_bytes: bytes, rows: int, columns: int
) -> npt.NDArray[np.uint8] | None:
    """The outline, checked against the finding and the picture (the reply is untrusted): there is
    one exactly when a tumor type is given."""
    typed = (
        finding is not None
        and finding.is_brain_mri
        and finding.label not in (None, TumorLabel.NO_TUMOR, TumorLabel.CANNOT_DETERMINE)
    )
    if not mask_bytes and not typed:
        return None
    if not typed or len(mask_bytes) != rows * columns:
        raise InferenceError(ErrorCode.ANALYSIS_FAILED)
    mask = np.frombuffer(mask_bytes, dtype=np.uint8).reshape(rows, columns)
    if mask.max() != 1:  # uint8: 0/1 only, and at least one pixel
        raise InferenceError(ErrorCode.ANALYSIS_FAILED)
    return mask


# ---------------------------------------------------------------------- 3D studies (D178)


@dataclass(frozen=True)
class StudyVolumes:
    """The clean study as the parsing child sent it: raw float32 voxels on the T1C's grid."""

    t1c: bytes
    t2: bytes
    shape: tuple[int, int, int]
    affine: tuple[float, ...]  # 16 numbers, row by row
    orientation_known: bool


@dataclass(frozen=True)
class ThreeDResult:
    model_name: str
    finding: Finding
    details: dict[str, JsonValue]
    labels: bytes  # uint8 label map on the T1C's grid; empty without a tumor


class ThreeDAnalysis(Protocol):
    """What the worker needs for a 3D study. Study3dService is the real one; tests use fakes."""

    def analyze_study(
        self, volumes: StudyVolumes, on_step: Callable[[str], None]
    ) -> ThreeDResult: ...


_CODES_3D = {
    "out_of_memory": ErrorCode.NOT_ENOUGH_MEMORY,
    "brain_not_found": ErrorCode.BRAIN_NOT_FOUND,
    "model_unavailable": ErrorCode.MODEL_UNAVAILABLE,
}


class Study3dService(_ModelProcess):
    """The 3D models: the gatekeeper (D249), the nnU-Net ensemble and the 3D classifier (D171,
    D178)."""

    _label = "3D models"

    def __init__(
        self,
        seg_dir: Path | None,
        classifier_dir: Path | None,
        brain_mask_dir: Path | None = None,
        gate_dir: Path | None = None,
        *,
        device: str = "auto",
        mirroring: str = "auto",
        module: str = SERVER_3D_MODULE,
        startup_timeout: float = STARTUP_TIMEOUT_SECONDS,
        message_gap: float = MESSAGE_GAP_3D_SECONDS,
        request_timeout: float = REQUEST_TIMEOUT_3D_SECONDS,
        retry_after: float = RETRY_AFTER_SECONDS,
        before_study: Callable[[], None] | None = None,
        memory: Callable[[], FreeMemory] = free_memory,
    ) -> None:
        """`before_study` makes room in memory (D196). It runs before a study unless there is
        already room for both: enough free memory, and a GPU that holds both (D241)."""
        # A process that uses a GPU reserves far more address space than memory (CUDA).
        self._memory_limit = MEMORY_LIMIT_3D_BYTES if device == "cpu" else None
        super().__init__(
            (seg_dir, classifier_dir, brain_mask_dir, gate_dir),
            options=(device, mirroring),
            module=module,
            startup_timeout=startup_timeout,
            retry_after=retry_after,
        )
        self._before_study = before_study
        self._memory = memory
        self._message_gap = message_gap
        self._request_timeout = request_timeout

    def analyze_study(self, volumes: StudyVolumes, on_step: Callable[[str], None]) -> ThreeDResult:
        """`on_step` gets each step the process reports, also when repeated (it runs in the
        caller's thread, between two reads). Raises InferenceError with the scan's error code."""
        voxels = volumes.shape[0] * volumes.shape[1] * volumes.shape[2]
        if len(volumes.t1c) != voxels * 4 or len(volumes.t2) != voxels * 4:
            raise InferenceError(ErrorCode.ANALYSIS_FAILED)
        self._make_room()
        self._ensure_running()
        header = {
            "shape": list(volumes.shape),
            "affine": list(volumes.affine),
            "orientation_known": volumes.orientation_known,
        }
        deadline = time.monotonic() + self._request_timeout
        try:
            self._timed(
                lambda: write_message(self._stdin(), header, volumes.t1c + volumes.t2),
                self._message_gap,
            )
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._kill()
                    raise _TimeoutError
                message = self._timed(
                    lambda: read_study_message(self._stdout()), min(self._message_gap, remaining)
                )
                if isinstance(message, Progress):
                    on_step(message.progress)
                    continue
                reply, labels = message
                break
        except _TimeoutError:
            logger.warning("3D models: a study took too long or the process stopped answering")
            raise InferenceError(ErrorCode.TIMEOUT) from None
        except (InferenceProtocolError, OSError, ValueError):
            logger.warning("3D models: the process stopped or answered nonsense; %s", self._end())
            self._kill()
            raise InferenceError(ErrorCode.ANALYSIS_FAILED) from None
        return self._result(reply, labels, voxels)

    @property
    def _shared_gpu(self) -> bool:
        return self.gpu_mb is not None and self.gpu_mb < SHARED_GPU_MB

    @property
    def _both_stay(self) -> bool:
        """The GPU holds the 3D models and the report model for good (D257): neither is ever sent
        away for the other. Known once the process has started."""
        return self.gpu_mb is not None and self.gpu_mb >= BOTH_STAY_GPU_MB

    def _make_room(self) -> None:
        needed = STUDY_NEEDS_LOADED_MB if self.running else STUDY_NEEDS_MB
        room = self._both_stay or (
            self.running and not self._shared_gpu and self._memory().holds(needed)
        )
        if not room and self._before_study is not None:
            self._before_study()
        if not self._wait_for(needed):
            logger.error(
                "3D models: not started, %s MB of memory free and %s MB needed",
                self._memory().allocatable_mb,
                needed,
            )
            raise InferenceError(ErrorCode.NOT_ENOUGH_MEMORY)

    def _wait_for(self, needed_mb: int) -> bool:
        deadline = time.monotonic() + WAIT_FOR_MEMORY_SECONDS
        while not self._memory().allows(needed_mb):
            if time.monotonic() >= deadline:
                return False
            time.sleep(1)
        return True

    def make_room_to_read(self) -> None:
        """Before any uploaded file is read (D255): the reading process needs memory too, and the
        report model may hold all of it. Never refuses: a small file may still fit."""
        if self._memory().allows(READ_NEEDS_MB):
            return
        if self._before_study is not None and not self._both_stay:
            self._before_study()
        if not self._wait_for(READ_NEEDS_MB):
            logger.warning(
                "little memory to read an upload: %s MB free", self._memory().allocatable_mb
            )

    def close_if_short(self, needed_mb: int) -> None:
        """Before the report model needs `needed_mb`: ends the process if that much is not free, or
        if they share a small GPU (D238, D241). The next study starts it again."""
        if self._both_stay:
            return
        if self.running and (self._shared_gpu or not self._memory().holds(needed_mb)):
            logger.info("3D models: process closed to make room in memory")
            self.close()

    @staticmethod
    def _result(reply: StudyReply, labels: bytes, voxels: int) -> ThreeDResult:
        if not reply.ok or reply.finding is None or reply.details is None:
            logger.error(
                "3D models: a study failed (%s): %s",
                reply.reason or "no reason",
                reply.error or "nothing more given",
            )
            raise InferenceError(_CODES_3D.get(reply.reason or "", ErrorCode.ANALYSIS_FAILED))
        if labels and len(labels) != voxels:
            raise InferenceError(ErrorCode.ANALYSIS_FAILED)
        return ThreeDResult(ANALYZER_3D_NAME, reply.finding, reply.details, labels)
