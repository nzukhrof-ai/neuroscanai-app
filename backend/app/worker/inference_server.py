"""The inference process:
`python -m app.worker.inference_server <gate> <cls4> <seg2d file> <cls2d_crop> [robust]`.

Started once by each worker (app/worker/inference_client.py) and kept running, so the models are
loaded once per worker, not once per scan (D152). Like the parsing child it has no database, no
keys and no secrets in its environment. It never sees an upload: only the 8-bit picture the
parsing child made from the cleaned image.

It loads the models (app/inference/real2d/loading.py) and says whether that worked; if not, it
gives the fixed reason and stops. Then it answers one request at a time until its input closes.
Nothing from a file or a traceback is ever printed; stderr is discarded by the parent.
"""

import sys
from collections.abc import Callable
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from app.inference.real2d.loading import LoadedModels

# Fixed, so the same picture always gives the same numbers on this machine: the last digits of a
# result can depend on how many threads computed it.
INFERENCE_THREADS = 4

# The last argument with ROBUST_2D_PREPROCESS=on; with off there is none.
ROBUST = "robust"


def _path(argument: str) -> Path | None:
    return Path(argument) if argument else None


def serve(
    load: "Callable[[], LoadedModels]", inp: IO[bytes], out: IO[bytes], *, robust: bool = False
) -> int:
    """`load` loads the models (the real loader in main(); tests give one with their own files).
    `robust`: each picture is first brought into the form the models were trained on (D258)."""
    import torch

    from app.core.failures import describe
    from app.inference.real2d.loading import ModelUnavailableError
    from app.inference.real2d.predict import analyze_picture
    from app.inference.real2d.robust import analyze_any_picture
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
    except Exception as exc:
        error = describe(exc).model_dump()
        write_message(out, {"ready": False, "reason": "load_failed", "error": error})
        return 0
    write_message(out, {"ready": True})

    while True:
        try:
            request, payload = read_request(inp)
        except InferenceProtocolError:
            return 0  # the worker closed the pipe (or sent garbage): stop
        try:
            picture = np.frombuffer(payload, dtype=np.uint8).reshape(request.rows, request.columns)
            seen = None
            if robust:
                result, seen = analyze_any_picture(models, picture)
            else:
                result = analyze_picture(models, picture)
            mask = b"" if result.mask is None else np.ascontiguousarray(result.mask).tobytes()
            finding, refusal = result.finding, result.refusal
            reply: dict[str, Any] = {
                "ok": True,
                "finding": finding.model_dump(mode="json") if finding is not None else None,
                "refusal": refusal.value if refusal is not None else None,
                "details": result.details,
                "mask_bytes": len(mask),
            }
            payload = mask
            if seen is not None:
                reply["seen"] = list(seen.shape)
                payload = mask + np.ascontiguousarray(seen).tobytes()
        except Exception as exc:  # MemoryError included: this picture failed, the process goes on
            reply, payload = {"ok": False, "error": describe(exc).model_dump()}, b""
        write_message(out, reply, payload)


def main() -> int:
    folders, options = sys.argv[1:5], sys.argv[5:]
    if len(folders) != 4 or options not in ([], [ROBUST]):
        return 2
    from app.inference.real2d.loading import ModelPaths, load_models

    paths = ModelPaths(*(_path(argument) for argument in folders))
    return serve(
        lambda: load_models(paths), sys.stdin.buffer, sys.stdout.buffer, robust=bool(options)
    )


if __name__ == "__main__":
    raise SystemExit(main())
