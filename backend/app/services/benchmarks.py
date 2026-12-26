"""Reading the results file of the Research page (D128). Small, so it is read and checked on every
request."""

import logging
from pathlib import Path

from pydantic import ValidationError

from app.schemas.benchmarks import BenchmarkFile

logger = logging.getLogger(__name__)

MAX_BYTES = 1024 * 1024


class BenchmarkFileError(Exception):
    """The file exists but cannot be used. Logged with the reason; the page only says it failed."""


def load_benchmarks(path: Path) -> BenchmarkFile | None:
    """None when there is no file yet. A file that fails any check is refused whole."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        logger.error("benchmarks: %s could not be read: %s", path, error.strerror)
        raise BenchmarkFileError from None
    if len(raw) > MAX_BYTES:
        logger.error("benchmarks: %s is larger than %d bytes", path, MAX_BYTES)
        raise BenchmarkFileError
    try:
        return BenchmarkFile.model_validate_json(raw)
    except ValidationError as error:
        logger.error("benchmarks: %s failed its check: %s", path, error.errors(include_url=False))
        raise BenchmarkFileError from None
