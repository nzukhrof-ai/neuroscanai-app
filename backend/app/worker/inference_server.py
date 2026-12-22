"""The inference process: `python -m app.worker.inference_server <gate dir> <classifier dir>`.

Started once by each worker (app/worker/inference_client.py) and kept running, so the models are
loaded once per worker, not once per scan (D152). Like the parsing child it has no database, no
keys and no secrets in its environment. It never sees an upload: only the 8-bit picture the
parsing child made from the cleaned image.

It loads both models (app/inference/real2d/loading.py) and says whether that worked; if not, it
gives the fixed reason and stops. Then it answers one request at a time until its input closes.
Nothing from a file or a traceback is ever printed; stderr is discarded by the parent.
"""

import sys
from collections.abc import Callable
from pathlib import Path
from typing import IO, TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from app.inference.real2d.loading import LoadedModels

# Fixed, so the same picture always gives the same numbers on this machine: the last digits of a
# result can depend on how many threads computed it.
INFERENCE_THREADS = 4


def _folder(argument: str) -> Path | None:
    return Path(argument) if argument else None


def serve(load: "Callable[[], LoadedModels]", inp: IO[bytes], out: IO[bytes]) -> int:
    """`load` loads the models (the real loader in main(); tests give one with their own files)."""
    import torch

    from app.inference.real2d.loading import ModelUnavailableError
    from app.inference.real2d.predict import analyze_picture
    from app.worker.inference_protocol import (
        InferenceProtocolError,
        read_request,
        write_message,
    )

    torch.set_num_threads(INFERENCE_THREADS)
    try:
        models = load()
    except ModelUnavailableError as exc:
        write_message(out, {"ready": False, "reason": exc.reason.value})
        return 0
    except Exception:
        write_message(out, {"ready": False, "reason": "load_failed"})
        return 0
    write_message(out, {"ready": True})

    while True:
        try:
            request, payload = read_request(inp)
        except InferenceProtocolError:
            return 0  # the worker closed the pipe (or sent garbage): stop
        try:
            picture = np.frombuffer(payload, dtype=np.uint8).reshape(request.rows, request.columns)
            result = analyze_picture(models, picture)
            reply = {
                "ok": True,
                "finding": result.finding.model_dump(mode="json"),
                "details": result.details,
            }
        except Exception:  # MemoryError included: this picture failed, the process goes on
            reply = {"ok": False}
        write_message(out, reply)


def main() -> int:
    if len(sys.argv) != 3:
        return 2
    from app.inference.real2d.loading import load_models

    gate_dir, classifier_dir = _folder(sys.argv[1]), _folder(sys.argv[2])
    return serve(lambda: load_models(gate_dir, classifier_dir), sys.stdin.buffer, sys.stdout.buffer)


if __name__ == "__main__":
    raise SystemExit(main())
