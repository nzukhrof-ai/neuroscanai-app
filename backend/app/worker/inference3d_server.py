"""The 3D inference process (D178):
`python -m app.worker.inference3d_server <seg> <cls> <hd-bet> <gate> <device> <mirroring>`
(the first four are folders).

Started by the worker on its first 3D study and kept running, so the models (about 500 MB, about a
minute to check and load) are loaded once per worker. Like the 2D process (inference_server.py) it
has no database, no keys and no secrets, never sees an upload (only the voxels the parsing child
cleaned) and prints nothing from a file or a traceback; stderr is discarded by the parent. What
went wrong with a study goes back in the reply, cleaned (core/failures.py), and the worker logs it.

While a study runs, a helper thread repeats the current step about every HEARTBEAT_SECONDS, so the
worker knows the process is alive and the page can say what is happening. Writes to stdout are
serialised by a lock.
"""

import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from app.inference.real3d.predict import Models, Options

INFERENCE_THREADS = 4  # as the 2D process: the same numbers on every run on one machine


def _folder(argument: str) -> Path | None:
    return Path(argument) if argument else None


class _Out:
    def __init__(self, stream: IO[bytes]) -> None:
        self._stream = stream
        self._lock = threading.Lock()

    def send(self, header: dict[str, Any], payload: bytes = b"") -> None:
        from app.worker.inference_protocol import write_message

        with self._lock:
            write_message(self._stream, header, payload)


class _Heartbeat:
    """Repeats the current step while a study runs."""

    def __init__(self, out: _Out, every: float) -> None:
        self._out, self._every = out, every
        self._step: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def step(self, name: str) -> None:
        self._step = name
        self._out.send({"progress": name})

    def __enter__(self) -> "_Heartbeat":
        self._stop.clear()

        def run() -> None:
            while not self._stop.wait(self._every):
                if self._step is not None:
                    self._out.send({"progress": self._step})

        self._thread = threading.Thread(target=run, name="heartbeat", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        self._step = None


def serve(
    load: "Callable[[], Models]",
    inp: IO[bytes],
    out_stream: IO[bytes],
    *,
    heartbeat_seconds: float | None = None,
    options: "Options | None" = None,
) -> int:
    """`load` loads the models (the real loaders in main(); tests give their own)."""
    import torch

    from app.core.failures import describe, is_out_of_memory
    from app.inference.real2d.loading import ModelUnavailableError
    from app.inference.real3d.brain import BrainNotFoundError
    from app.inference.real3d.predict import Options, analyze_study, choose_device
    from app.worker.inference3d_protocol import HEARTBEAT_SECONDS, read_study_request
    from app.worker.inference_protocol import InferenceProtocolError

    torch.set_num_threads(INFERENCE_THREADS)
    out = _Out(out_stream)
    options = options or Options()
    try:
        device = choose_device(options.device)
        models = load()
    except ModelUnavailableError as exc:
        out.send({"ready": False, "reason": exc.reason.value})
        return 0
    except Exception as exc:
        error = describe(exc).model_dump()
        out.send({"ready": False, "reason": "load_failed", "error": error})
        return 0
    ready: dict[str, Any] = {"ready": True}
    if device.type == "cuda":
        ready["gpu_mb"] = torch.cuda.get_device_properties(device).total_memory // (1024 * 1024)
    out.send(ready)

    while True:
        try:
            request, t1c_bytes, t2_bytes = read_study_request(inp)
        except InferenceProtocolError:
            return 0  # the worker closed the pipe (or sent garbage): stop
        reply: dict[str, Any]
        payload = b""
        try:
            with _Heartbeat(out, heartbeat_seconds or HEARTBEAT_SECONDS) as beat:
                t1c = np.frombuffer(t1c_bytes, dtype=np.float32).reshape(request.shape)
                t2 = np.frombuffer(t2_bytes, dtype=np.float32).reshape(request.shape)
                result = analyze_study(
                    models,
                    t1c,
                    t2,
                    request.affine_matrix(),
                    request.orientation_known,
                    progress=beat.step,
                    options=options,
                )
            tumor = bool(result.labels.any())
            payload = (
                np.ascontiguousarray(result.labels, dtype=np.uint8).tobytes() if tumor else b""
            )
            reply = {
                "ok": True,
                "finding": result.finding.model_dump(mode="json"),
                "details": result.details,
                "mask_bytes": len(payload),
            }
        except Exception as exc:  # MemoryError included: this study failed, the process goes on
            if is_out_of_memory(exc):
                reason = "out_of_memory"
            elif isinstance(exc, BrainNotFoundError):
                reason = "brain_not_found"
            elif isinstance(exc, ModelUnavailableError):
                reason = "model_unavailable"
            else:
                reason = "failed"
            reply = {"ok": False, "reason": reason, "error": describe(exc).model_dump()}
            payload = b""
        del t1c_bytes, t2_bytes
        out.send(reply, payload)


def main() -> int:
    if len(sys.argv) != 7:
        return 2
    from app.inference.real3d.gate import load_gate_3d
    from app.inference.real3d.loading import load_brain_mask, load_classifier, load_segmentation
    from app.inference.real3d.predict import Models, Options

    seg_dir, cls_dir, brain_dir, gate_dir = (_folder(argument) for argument in sys.argv[1:5])
    options = Options(device=sys.argv[5], mirroring=sys.argv[6])

    def load() -> Models:
        return Models(
            load_segmentation(seg_dir),
            load_classifier(cls_dir),
            load_brain_mask(brain_dir),
            load_gate_3d(gate_dir),
        )

    return serve(load, sys.stdin.buffer, sys.stdout.buffer, options=options)


if __name__ == "__main__":
    raise SystemExit(main())
