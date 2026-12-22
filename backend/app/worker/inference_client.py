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
"""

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

from app.inference.contract import Finding
from app.inference.real2d.manifest import ANALYZER_NAME
from app.worker.errors import ErrorCode
from app.worker.inference_protocol import (
    InferenceProtocolError,
    read_ready,
    read_reply,
    write_message,
)
from app.worker.limits import GB
from app.worker.sandbox import BACKEND_DIR, _linux_limits, minimal_env

logger = logging.getLogger(__name__)

SERVER_MODULE = "app.worker.inference_server"
STARTUP_TIMEOUT_SECONDS = 600.0
REQUEST_TIMEOUT_SECONDS = 60.0
RETRY_AFTER_SECONDS = 60.0
MEMORY_LIMIT_BYTES = 8 * GB  # Linux only; torch reserves much more address space than it uses
THREADS = "4"  # app.worker.inference_server.INFERENCE_THREADS, before torch is imported

T = TypeVar("T")


class InferenceError(Exception):
    """The 2D analysis did not give a result; `code` is the scan's error code."""

    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code.value)
        self.code = code


@dataclass(frozen=True)
class TwoDResult:
    model_name: str
    finding: Finding
    details: dict[str, JsonValue]


class TwoDAnalysis(Protocol):
    """What the worker needs for a 2D image. InferenceService is the real one; tests use fakes."""

    def analyze(self, picture: npt.NDArray[np.uint8]) -> TwoDResult: ...


class _TimeoutError(Exception):
    pass


class InferenceService:
    def __init__(
        self,
        gate_dir: Path | None,
        classifier_dir: Path | None,
        *,
        module: str = SERVER_MODULE,
        startup_timeout: float = STARTUP_TIMEOUT_SECONDS,
        request_timeout: float = REQUEST_TIMEOUT_SECONDS,
        retry_after: float = RETRY_AFTER_SECONDS,
    ) -> None:
        self._args = [str(gate_dir or ""), str(classifier_dir or "")]
        self._module = module
        self._startup_timeout = startup_timeout
        self._request_timeout = request_timeout
        self._retry_after = retry_after
        self._process: subprocess.Popen[bytes] | None = None
        self._failed_at: float | None = None  # monotonic time of the last failed start

    # ---------- lifecycle ----------

    def _spawn(self) -> subprocess.Popen[bytes]:
        env = minimal_env()
        env.update({"OMP_NUM_THREADS": THREADS, "MKL_NUM_THREADS": THREADS})
        preexec = _linux_limits(MEMORY_LIMIT_BYTES) if sys.platform == "linux" else None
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
            logger.error("2D models: the inference process could not be started")
            self._failed_at = time.monotonic()
            return False
        self._process = process
        try:
            ready = self._timed(lambda: read_ready(self._stdout()), self._startup_timeout)
        except (_TimeoutError, InferenceProtocolError):
            logger.error("2D models: the inference process did not start properly")
            self._give_up()
            return False
        if not ready.ready:
            logger.error(
                "2D models not available (%s); 2D scans fail until this is fixed", ready.reason
            )
            self._give_up()
            return False
        self._failed_at = None
        logger.info("2D models loaded (%s)", ANALYZER_NAME)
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

    def analyze(self, picture: npt.NDArray[np.uint8]) -> TwoDResult:
        if picture.ndim != 2 or picture.dtype != np.uint8:
            raise InferenceError(ErrorCode.ANALYSIS_FAILED)
        if not self.running:
            recently_failed = (
                self._failed_at is not None
                and time.monotonic() - self._failed_at < self._retry_after
            )
            if recently_failed or not self.start():
                raise InferenceError(ErrorCode.MODEL_UNAVAILABLE)
        rows, columns = picture.shape

        def exchange() -> Any:
            write_message(
                self._stdin(),
                {"rows": rows, "columns": columns},
                np.ascontiguousarray(picture).tobytes(),
            )
            return read_reply(self._stdout())

        try:
            reply = self._timed(exchange, self._request_timeout)
        except _TimeoutError:
            logger.warning("2D models: a picture took longer than %s s", self._request_timeout)
            raise InferenceError(ErrorCode.TIMEOUT) from None
        except (InferenceProtocolError, OSError, ValueError):
            logger.warning("2D models: the inference process stopped or answered nonsense")
            self._kill()
            raise InferenceError(ErrorCode.ANALYSIS_FAILED) from None
        if not reply.ok or reply.finding is None or reply.details is None:
            raise InferenceError(ErrorCode.ANALYSIS_FAILED)
        return TwoDResult(ANALYZER_NAME, reply.finding, reply.details)
