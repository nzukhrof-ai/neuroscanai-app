"""A stand-in 3D inference process: speaks the protocol of app/worker/inference3d_server.py without
torch. `python -m tests.fake_inference3d_server <mode> ...`. Modes: good, gpu_4gb, gpu_12gb,
gpu_16gb, gpu_24gb,
no_start, crash, and the failures below."""

import sys

from app.worker.inference3d_protocol import read_study_request
from app.worker.inference_protocol import InferenceProtocolError, write_message

WHERE = "app/inference/real3d/predict.py:142 segment"
FAILURES = {
    "no_memory": ("out_of_memory", "RuntimeError", "not enough memory: you tried to allocate 9"),
    "no_brain": ("brain_not_found", "BrainNotFoundError", "the brain mask holds 12 mL"),
    "no_hdbet": ("model_unavailable", "ModelUnavailableError", "hd-bet: not_configured"),
    "broken": ("failed", "ValueError", "broken"),
}


def told(kind: str, message: str) -> dict[str, object]:
    return {"type": kind, "where": WHERE, "message": message, "free_mb": 700}


def main() -> int:
    mode = sys.argv[1]
    out, inp = sys.stdout.buffer, sys.stdin.buffer
    if mode == "no_start":
        error = told("OSError", "The paging file is too small")
        write_message(out, {"ready": False, "reason": "load_failed", "error": error})
        return 0
    gpu = {"gpu_4gb": 4096, "gpu_12gb": 12288, "gpu_16gb": 15360, "gpu_24gb": 24576}.get(mode)
    write_message(out, {"ready": True, **({"gpu_mb": gpu} if gpu else {})})
    while True:
        try:
            read_study_request(inp)
        except InferenceProtocolError:
            return 0
        if mode == "crash":
            return 3
        if mode in FAILURES:
            reason, kind, message = FAILURES[mode]
            write_message(out, {"ok": False, "reason": reason, "error": told(kind, message)})
            continue
        finding = {"is_brain_mri": True, "label": "no_tumor", "confidence": 0.9}
        write_message(out, {"ok": True, "finding": finding, "details": {}})


if __name__ == "__main__":
    raise SystemExit(main())
