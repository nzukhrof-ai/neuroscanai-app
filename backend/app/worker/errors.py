"""Fixed error codes for a scan that could not be processed. Never free text from the file.

"Rejected" means the file was read but is not accepted (the user must upload something else);
"failed" means processing went wrong. The texts shown to users are in app/schemas/scans.py.
"""

from enum import StrEnum


class ErrorCode(StrEnum):
    # failed
    UNREADABLE = "unreadable"
    COMPRESSED_UNREADABLE = "compressed_unreadable"  # damaged compressed DICOM pixels (D226)
    TIMEOUT = "timeout"
    WORKER_FAILED = "worker_failed"
    EXPIRED = "expired"  # waited in quarantine longer than allowed (worker not running)
    INTERRUPTED = "interrupted"  # the worker stopped while processing it
    ANALYSIS_FAILED = "analysis_failed"  # the analyzer failed or broke the facts card contract
    NOT_ENOUGH_MEMORY = "not_enough_memory"  # too little free on the server, not the file's fault
    BRAIN_NOT_FOUND = "brain_not_found"  # the brain mask step found no plausible brain (D239)
    MODEL_UNAVAILABLE = "model_unavailable"  # a real model file is missing, changed or broken
    STUDY_INCOMPLETE = "study_incomplete"  # the T2 of a 3D study did not arrive in time (D177)
    SERIES_NOT_CHOSEN = "series_not_chosen"  # no choice from the list in time (D227)
    # rejected
    NOT_MRI = "not_mri"
    NOT_BRAIN_MRI = "not_brain_mri"  # the analyzer's safety gate
    SKULL_STRIPPED = "skull_stripped"  # a 2D image without the skull: the models need it (D188)
    NO_IMAGE_DATA = "no_image_data"
    MULTIPLE_SERIES = "multiple_series"
    IRREGULAR_SLICES = "irregular_slices"
    MULTIFRAME_DICOM = "multiframe_dicom"
    COMPRESSED_DICOM = "compressed_dicom"  # a kind of compression that is not accepted
    NOT_GRAYSCALE = "not_grayscale"
    UNSUPPORTED_SHAPE = "unsupported_shape"
    IMAGE_TOO_LARGE = "image_too_large"
    VOLUME_TOO_LARGE = "volume_too_large"
    TOO_LARGE_TO_PROCESS = "too_large_to_process"
    ARCHIVE_UNSAFE = "archive_unsafe"  # results from before D244; now one of the next four
    ARCHIVE_PATHS = "archive_paths"
    ARCHIVE_PASSWORD = "archive_password"  # noqa: S105  # nosec B105  (a label, not a secret)
    ARCHIVE_NESTED = "archive_nested"
    ARCHIVE_COMPRESSION = "archive_compression"
    SEVERAL_CASES = "several_cases"  # a zip with several cases or patients
    ZIP_OF_NIFTI = "zip_of_nifti"  # one case, but as NIfTI files
    ARCHIVE_TOO_LARGE = "archive_too_large"
    # 3D studies (D177)
    NEEDS_T2 = "needs_t2"  # a single upload that is a 3D volume: 3D analysis needs T1C + T2
    NO_USABLE_SERIES = "no_usable_series"  # none for the T1C, or none for the T2 (D227)
    TOO_MANY_SERIES = "too_many_series"
    STUDY_NOT_3D = "study_not_3d"  # a file of a 3D study is a 2D image
    STUDY_MISMATCH = "study_mismatch"  # the files record different patients or studies
    STUDY_SAME_IMAGE = "study_same_image"  # the same series or image was given twice
    STUDY_DIFFERENT_GRID = "study_different_grid"  # not on one voxel grid (size, spacing, position)

    @property
    def is_rejection(self) -> bool:
        return self not in _FAILURES


_FAILURES = frozenset(
    {
        ErrorCode.UNREADABLE,
        ErrorCode.COMPRESSED_UNREADABLE,
        ErrorCode.TIMEOUT,
        ErrorCode.WORKER_FAILED,
        ErrorCode.EXPIRED,
        ErrorCode.INTERRUPTED,
        ErrorCode.ANALYSIS_FAILED,
        ErrorCode.NOT_ENOUGH_MEMORY,
        ErrorCode.BRAIN_NOT_FOUND,
        ErrorCode.MODEL_UNAVAILABLE,
        ErrorCode.STUDY_INCOMPLETE,
        ErrorCode.SERIES_NOT_CHOSEN,
    }
)


class ParseError(Exception):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code.value)
        self.code = code
