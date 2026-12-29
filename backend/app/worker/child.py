"""The parsing and analysis child process.

    python -m app.worker.child <upload format> <analyzer>                   one upload
    python -m app.worker.child study <T1C format> <T2 format> <analyzer>    a 3D study (D177)
    python -m app.worker.child study <T1C format> none <analyzer>           without a T2 (D181)
    python -m app.worker.child series <format> <one-time key>               which series (D227)

Reads the plaintext from stdin (a study: both files, app.worker.protocol.pack_inputs), cleans it,
and writes the result (app/worker/protocol.py) to stdout. `<analyzer>` is the one for 3D volumes.

- One upload must be a 2D image: the child sends the 8-bit picture the real 2D models take, and the
  worker's inference process analyses it (D152), so torch is never loaded next to an untrusted file.
  A single upload that turns out to be a 3D volume is refused (`needs_t2`): 3D analysis needs the
  T1C and the T2 of one study, never one of them alone (D171).
- A study: both files cleaned and checked to belong together (app.worker.parsing.clean.clean_study).
  With the real 3D models (D178) the child sends back the clean T1C and T2, as files to store and as
  voxels for the worker's 3D inference process, so torch is never loaded next to an untrusted file.
  With a stand-in analyzer that runs here (the mock, in tests), the clean T1C and T2, the finding
  and, when a tumor was found, the mask are sent back.

- `series`: which series an upload of a 3D study holds, from the headers; and, when there are
  several, each usable one as its own zip with a small picture (app.worker.parsing.series).

It is given nothing else: no database, no keys, no secrets in its environment, no network use.
If a damaged or hostile file ever took over a parser, there would be nothing here to steal.
The parent (app/worker/sandbox.py) adds a time limit and, on Linux, a memory limit; both cover
the analysis too.

Errors are reported only as fixed codes, and for an unexpected one its kind, the place in the code
and the free memory, for the worker's log (D255). Never its text, which could quote the file.
"""

import re
import sys
from typing import BinaryIO

import numpy as np

from app.core.failures import describe, is_out_of_memory
from app.core.memory import free_memory
from app.inference.analyzer import Analyzer, check_output
from app.inference.real2d.slices import model_slice
from app.inference.registry import ANALYZERS, REAL_3D_ANALYZER, get_analyzer
from app.models import InputType, UploadFormat
from app.worker import limits
from app.worker.errors import ErrorCode, ParseError
from app.worker.parsing.clean import ImageFormat, clean_study, clean_upload
from app.worker.parsing.series import list_series
from app.worker.parsing.volume import nifti_gz
from app.worker.protocol import (
    ChildReport,
    ProtocolError,
    encode,
    encode_header,
    unpack_inputs,
)

STUDY = "study"
SERIES = "series"
NO_T2 = "none"  # in place of the T2's format


def _failed(code: ErrorCode) -> bytes:
    return encode(ChildReport(ok=False, error_code=code), {})


def _broke(exc: Exception, otherwise: ErrorCode) -> bytes:
    """An unexpected error. Running out of memory is told apart from a bad file (D255)."""
    code = _out_of_memory_code() if is_out_of_memory(exc) else otherwise
    error = describe(exc).model_copy(update={"message": ""})
    return encode(ChildReport(ok=False, error_code=code, error=error), {})


def _out_of_memory_code() -> ErrorCode:
    """The scan is too large only when it hit this process's own limit while the computer still had
    more than that (Linux). Otherwise the computer is short of memory, whatever the file."""
    own_limit = sys.platform == "linux"
    if own_limit and free_memory().allows(limits.MEMORY_LIMIT_BYTES // limits.MB):
        return ErrorCode.TOO_LARGE_TO_PROCESS
    return ErrorCode.NOT_ENOUGH_MEMORY


def run(upload_format: UploadFormat, data: bytes) -> bytes:
    """One upload. Only a 2D image is accepted; it is not analysed here."""
    try:
        cleaned = clean_upload(upload_format, data)
    except ParseError as exc:
        return _failed(exc.code)
    except Exception as exc:  # any other parser failure: the file could not be read
        return _broke(exc, ErrorCode.UNREADABLE)

    if cleaned.input_type is InputType.IMAGE_2D:
        try:
            picture = model_slice(
                cleaned.analysis_input, from_volume=cleaned.image_format is not ImageFormat.PNG
            )
        except Exception as exc:
            return _broke(exc, ErrorCode.ANALYSIS_FAILED)
        rows, columns = picture.shape
        x, y, z = cleaned.analysis_input.pixels.shape
        report = ChildReport(
            ok=True,
            input_type=cleaned.input_type,
            burned_in_text=cleaned.burned_in_text,
            orientation_missing=cleaned.orientation_missing,
            image_format=cleaned.image_format,
            picture_shape=(rows, columns),
            image_shape=(x, y, z),
            affine=tuple(float(v) for v in np.asarray(cleaned.affine, dtype=np.float64).ravel()),
        )
        return encode(report, {"image": cleaned.image, "picture": picture.tobytes()})

    return _failed(ErrorCode.NEEDS_T2)


def run_study(
    formats: tuple[UploadFormat, UploadFormat | None], analyzer: Analyzer | None, data: bytes
) -> bytes:
    """`analyzer` None: the real 3D models analyse the study outside the child (D178). A T2 format
    of None: the study has no T2, and `data` holds the T1C only (D181)."""
    t1c_format, t2_format = formats
    try:
        inputs = unpack_inputs(data, 1 if t2_format is None else 2)
    except ProtocolError:
        return _failed(ErrorCode.WORKER_FAILED)  # the parent sent something malformed
    try:
        study = clean_study(
            (t1c_format, inputs[0]), None if t2_format is None else (t2_format, inputs[1])
        )
    except ParseError as exc:
        return _failed(exc.code)
    except Exception as exc:
        return _broke(exc, ErrorCode.UNREADABLE)
    del inputs
    images = {"image": study.t1c_image}
    if study.t2_image is not None:
        images["image_t2"] = study.t2_image

    if analyzer is None:
        try:
            t1c_voxels = np.ascontiguousarray(study.t1c.pixels, dtype=np.float32)
            t2_voxels = np.ascontiguousarray(study.t2_voxels, dtype=np.float32)
            if t1c_voxels.ndim != 3 or t1c_voxels.shape != t2_voxels.shape:
                return _failed(ErrorCode.STUDY_DIFFERENT_GRID)
            x, y, z = t1c_voxels.shape
            report = ChildReport(
                ok=True,
                input_type=InputType.VOLUME_3D,
                burned_in_text=study.burned_in_text,
                orientation_missing=study.orientation_missing,
                image_format=ImageFormat.NIFTI_GZ,
                study_match_checked=study.match_checked,
                t2_empty=study.t2_empty,
                volume_shape=(x, y, z),
                affine=tuple(float(v) for v in np.asarray(study.affine, dtype=np.float64).ravel()),
            )
            files = {
                **images,
                "t1c_voxels": t1c_voxels.tobytes(),
                "t2_voxels": t2_voxels.tobytes(),
            }
        except MemoryError as exc:
            return _broke(exc, ErrorCode.UNREADABLE)
        return encode(report, files)

    try:
        output = analyzer.analyze(study.t1c)
        check_output(study.t1c, output)
        files = dict(images)
        if output.mask is not None:
            files["mask"] = nifti_gz(
                output.mask, study.affine, orientation_known=study.orientation_known
            )
    except Exception as exc:  # the analyzer failed, or its output does not fit the image
        return _broke(exc, ErrorCode.ANALYSIS_FAILED)

    report = ChildReport(
        ok=True,
        input_type=InputType.VOLUME_3D,
        burned_in_text=study.burned_in_text,
        orientation_missing=study.orientation_missing,
        image_format=ImageFormat.NIFTI_GZ,
        model_name=analyzer.name,
        finding=output.finding,
        study_match_checked=study.match_checked,
        t2_empty=study.t2_empty,
    )
    return encode(report, files)


def run_series(upload_format: UploadFormat, key: bytes, data: bytes, out: BinaryIO) -> None:
    """Written file by file: the files together may be as large as the upload."""
    try:
        series, files = list_series(upload_format, data, key)
        header = encode_header(ChildReport(ok=True, series=tuple(series)), files)
    except ParseError as exc:
        out.write(_failed(exc.code))
        return
    except Exception as exc:
        out.write(_broke(exc, ErrorCode.UNREADABLE))
        return
    out.write(header)
    for content in files.values():
        out.write(content)


def _formats(names: list[str]) -> list[UploadFormat] | None:
    try:
        return [UploadFormat(name) for name in names]
    except ValueError:
        return None


def main() -> int:
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == SERIES:
        listed = _formats(args[1:2])
        if listed is None or not re.fullmatch(r"[0-9a-f]{64}", args[2]):
            return 2
        data = sys.stdin.buffer.read()
        run_series(listed[0], bytes.fromhex(args[2]), data, sys.stdout.buffer)
        sys.stdout.buffer.flush()
        return 0
    if not args or (args[-1] not in ANALYZERS and args[-1] != REAL_3D_ANALYZER):
        return 2
    analyzer = None if args[-1] == REAL_3D_ANALYZER else get_analyzer(args[-1])
    if len(args) == 4 and args[0] == STUDY:
        with_t2 = args[2] != NO_T2
        formats = _formats(args[1:3] if with_t2 else args[1:2])
        if formats is None:
            return 2
        t2_format = formats[1] if with_t2 else None
        data = sys.stdin.buffer.read()
        sys.stdout.buffer.write(run_study((formats[0], t2_format), analyzer, data))
    elif len(args) == 2:
        single = _formats(args[:1])
        if single is None:
            return 2
        data = sys.stdin.buffer.read()
        sys.stdout.buffer.write(run(single[0], data))
    else:
        return 2
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
