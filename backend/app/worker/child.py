"""The parsing and analysis child process: `python -m app.worker.child <upload format> <analyzer>`.

Reads the upload's plaintext from stdin, cleans it, runs the analyzer on the clean pixels, and
writes the result (app/worker/protocol.py) to stdout: the clean image, the analyzer's finding and,
when it found a tumor, the mask. `<analyzer>` is the one for 3D volumes. A 2D image is not analysed
here: the child sends the 8-bit picture the real 2D models take, and the worker's inference process
analyses it (D152), so torch is never loaded next to an untrusted file.

It is given nothing else: no database, no keys, no secrets in its environment, no network use.
If a damaged or hostile file ever took over a parser, there would be nothing here to steal.
The parent (app/worker/sandbox.py) adds a time limit and, on Linux, a memory limit; both cover
the analysis too.

Errors are reported only as fixed codes. Nothing from the file, and no traceback, is ever printed.
"""

import sys

from app.inference.analyzer import Analyzer, check_output
from app.inference.real2d.slices import model_slice
from app.inference.registry import ANALYZERS, get_analyzer
from app.models import InputType, UploadFormat
from app.worker.errors import ErrorCode, ParseError
from app.worker.parsing.clean import ImageFormat, clean_upload
from app.worker.parsing.volume import nifti_gz
from app.worker.protocol import ChildReport, encode


def _failed(code: ErrorCode) -> bytes:
    return encode(ChildReport(ok=False, error_code=code), {})


def run(upload_format: UploadFormat, analyzer: Analyzer, data: bytes) -> bytes:
    try:
        cleaned = clean_upload(upload_format, data)
    except ParseError as exc:
        return _failed(exc.code)
    except MemoryError:
        return _failed(ErrorCode.TOO_LARGE_TO_PROCESS)
    except Exception:  # any other parser failure: the file could not be read
        return _failed(ErrorCode.UNREADABLE)

    if cleaned.input_type is InputType.IMAGE_2D:
        try:
            picture = model_slice(
                cleaned.analysis_input, from_volume=cleaned.image_format is not ImageFormat.PNG
            )
        except MemoryError:
            return _failed(ErrorCode.TOO_LARGE_TO_PROCESS)
        except Exception:
            return _failed(ErrorCode.ANALYSIS_FAILED)
        rows, columns = picture.shape
        report = ChildReport(
            ok=True,
            input_type=cleaned.input_type,
            burned_in_text=cleaned.burned_in_text,
            orientation_missing=cleaned.orientation_missing,
            image_format=cleaned.image_format,
            picture_shape=(rows, columns),
        )
        return encode(report, {"image": cleaned.image, "picture": picture.tobytes()})

    try:
        output = analyzer.analyze(cleaned.analysis_input)
        check_output(cleaned.analysis_input, output)
        files = {"image": cleaned.image}
        if output.mask is not None:
            files["mask"] = nifti_gz(
                output.mask, cleaned.affine, orientation_known=cleaned.orientation_known
            )
    except MemoryError:
        return _failed(ErrorCode.TOO_LARGE_TO_PROCESS)
    except Exception:  # the analyzer failed, or its output does not fit the image
        return _failed(ErrorCode.ANALYSIS_FAILED)

    report = ChildReport(
        ok=True,
        input_type=cleaned.input_type,
        burned_in_text=cleaned.burned_in_text,
        orientation_missing=cleaned.orientation_missing,
        image_format=cleaned.image_format,
        model_name=analyzer.name,
        finding=output.finding,
    )
    return encode(report, files)


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[2] not in ANALYZERS:
        return 2
    try:
        upload_format = UploadFormat(sys.argv[1])
    except ValueError:
        return 2
    analyzer = get_analyzer(sys.argv[2])
    data = sys.stdin.buffer.read()
    sys.stdout.buffer.write(run(upload_format, analyzer, data))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
