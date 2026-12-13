"""The parsing child process: `python -m app.worker.child <upload format>`.

Reads the upload's plaintext from stdin, writes the result (app/worker/protocol.py) to stdout.
It is given nothing else: no database, no keys, no secrets in its environment, no network use.
If a damaged or hostile file ever took over a parser, there would be nothing here to steal.
The parent (app/worker/sandbox.py) adds a time limit and, on Linux, a memory limit.

Errors are reported only as fixed codes. Nothing from the file, and no traceback, is ever printed.
"""

import sys

from app.models import UploadFormat
from app.worker.errors import ErrorCode, ParseError
from app.worker.parsing.clean import clean_upload
from app.worker.protocol import ChildReport, encode


def run(upload_format: UploadFormat, data: bytes) -> bytes:
    try:
        cleaned = clean_upload(upload_format, data)
    except ParseError as exc:
        return encode(ChildReport(ok=False, error_code=exc.code), {})
    except MemoryError:
        return encode(ChildReport(ok=False, error_code=ErrorCode.TOO_LARGE_TO_PROCESS), {})
    except Exception:  # any other parser failure: the file could not be read
        return encode(ChildReport(ok=False, error_code=ErrorCode.UNREADABLE), {})
    report = ChildReport(
        ok=True,
        input_type=cleaned.input_type,
        burned_in_text=cleaned.burned_in_text,
        image_format=cleaned.image_format,
    )
    return encode(report, {"image": cleaned.image})


def main() -> int:
    if len(sys.argv) != 2:
        return 2
    try:
        upload_format = UploadFormat(sys.argv[1])
    except ValueError:
        return 2
    data = sys.stdin.buffer.read()
    sys.stdout.buffer.write(run(upload_format, data))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
