"""Fixed error codes for a scan that could not be processed. Never free text from the file.

"Rejected" means the file was read but is not accepted (the user must upload something else);
"failed" means processing went wrong. The texts shown to users are in app/schemas/scans.py.
"""

from enum import StrEnum


class ErrorCode(StrEnum):
    # failed
    UNREADABLE = "unreadable"
    TIMEOUT = "timeout"
    WORKER_FAILED = "worker_failed"
    EXPIRED = "expired"  # waited in quarantine longer than allowed (worker not running)
    INTERRUPTED = "interrupted"  # the worker stopped while processing it
    ANALYSIS_FAILED = "analysis_failed"  # the analyzer failed or broke the facts card contract
    MODEL_UNAVAILABLE = "model_unavailable"  # a real model file is missing, changed or broken
    # rejected
    NOT_MRI = "not_mri"
    NOT_BRAIN_MRI = "not_brain_mri"  # the analyzer's safety gate
    NO_IMAGE_DATA = "no_image_data"
    MULTIPLE_SERIES = "multiple_series"
    IRREGULAR_SLICES = "irregular_slices"
    MULTIFRAME_DICOM = "multiframe_dicom"
    COMPRESSED_DICOM = "compressed_dicom"
    NOT_GRAYSCALE = "not_grayscale"
    UNSUPPORTED_SHAPE = "unsupported_shape"
    IMAGE_TOO_LARGE = "image_too_large"
    VOLUME_TOO_LARGE = "volume_too_large"
    TOO_LARGE_TO_PROCESS = "too_large_to_process"
    ARCHIVE_UNSAFE = "archive_unsafe"
    ARCHIVE_TOO_LARGE = "archive_too_large"

    @property
    def is_rejection(self) -> bool:
        return self not in _FAILURES


_FAILURES = frozenset(
    {
        ErrorCode.UNREADABLE,
        ErrorCode.TIMEOUT,
        ErrorCode.WORKER_FAILED,
        ErrorCode.EXPIRED,
        ErrorCode.INTERRUPTED,
        ErrorCode.ANALYSIS_FAILED,
        ErrorCode.MODEL_UNAVAILABLE,
    }
)


class ParseError(Exception):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code.value)
        self.code = code
