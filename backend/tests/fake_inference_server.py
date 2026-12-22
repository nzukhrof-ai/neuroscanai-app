"""A stand-in inference process for tests of the worker's client: speaks the protocol of
app/worker/inference_server.py without torch. `python -m tests.fake_inference_server <mode> <x>`.

Modes: ready, unavailable, bad_start, slow_start, slow, crash, garbage, not_ok."""

import sys
import time

from app.worker.inference_protocol import InferenceProtocolError, read_request, write_message


def main() -> int:
    mode = sys.argv[1].rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    out, inp = sys.stdout.buffer, sys.stdin.buffer
    if mode == "unavailable":
        write_message(out, {"ready": False, "reason": "file_missing"})
        return 0
    if mode == "bad_start":
        out.write(b"\x00\x00\x00\x05hello")
        out.flush()
        return 0
    if mode == "slow_start":
        time.sleep(60)
    write_message(out, {"ready": True})
    while True:
        try:
            request, payload = read_request(inp)
        except InferenceProtocolError:
            return 0
        if mode == "slow":
            time.sleep(60)
        if mode == "crash":
            return 3
        if mode == "garbage":
            write_message(out, {"ok": True, "finding": {"is_brain_mri": "yes"}, "details": {}})
            continue
        if mode == "not_ok":
            write_message(out, {"ok": False})
            continue
        bright = sum(payload) / len(payload) > 127
        write_message(
            out,
            {
                "ok": True,
                "finding": {"is_brain_mri": True, "label": "pituitary", "confidence": 0.8}
                if bright
                else {"is_brain_mri": False},
                "details": {"rows": request.rows, "columns": request.columns},
            },
        )


if __name__ == "__main__":
    raise SystemExit(main())
