"""What may be logged about an error in a model process (SECURITY.md section 7; D238).

These errors used to be thrown away, so nobody could tell why a scan failed. Logged now: the kind of
error, where in the code it happened, its text after cleaning, and how much memory was free. The
model processes never get a name, an ID or a file name, only voxels; the cleaning is the second
safeguard: quoted text and paths are removed, only plain characters are kept, and it is cut short.

No torch import here: the worker uses this module too.
"""

import re
import traceback
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from app.core.memory import free_memory

MAX_TEXT = 300
_PLAIN = r"^[\x20-\x7e]*$"

# As torch (GPU and CPU), numpy, SimpleITK and Windows (error 1455) say it.
_OUT_OF_MEMORY = (
    "out of memory",
    "not enough memory",
    "unable to allocate",
    "cannot allocate memory",
    "failed to allocate",
    "bad allocation",
    "bad_alloc",
    "paging file",
)


class FailureReport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    type: str = Field(max_length=MAX_TEXT, pattern=_PLAIN)
    where: str = Field(max_length=MAX_TEXT, pattern=_PLAIN)
    message: str = Field(max_length=MAX_TEXT, pattern=_PLAIN)
    free_mb: int | None = None

    def __str__(self) -> str:
        free = "unknown" if self.free_mb is None else f"{self.free_mb} MB"
        return f"{self.type} at {self.where}: {self.message or '(no text)'}; free memory {free}"


def is_out_of_memory(exc: BaseException) -> bool:
    text = str(exc).lower()
    return isinstance(exc, MemoryError) or any(part in text for part in _OUT_OF_MEMORY)


def clean_text(text: str) -> str:
    """Without quoted parts, paths and anything but plain characters; at most MAX_TEXT long."""
    text = re.sub(r"'[^']*'|\"[^\"]*\"|`[^`]*`", "<text>", text)
    text = re.sub(r"(?:[A-Za-z]:)?(?:[\\/][^\s\\/:]+){2,}[\\/]?", "<path>", text)
    text = re.sub(r"[^\x20-\x7e]+", " ", text)
    return re.sub(r" {2,}", " ", text).strip()[:MAX_TEXT]


def _place(filename: str, line: int | None, function: str) -> str:
    """The file without the folders in front of the project or the library."""
    parts = Path(filename).parts
    for start in ("site-packages", "app"):
        if start in parts:
            index = len(parts) - 1 - parts[::-1].index(start)
            parts = parts[index + (start == "site-packages") :]
            break
    else:
        parts = parts[-1:]
    return f"{'/'.join(parts)}:{line} {function}"


def describe(exc: BaseException) -> FailureReport:
    """The last place in this project's code and, when it differs, where the error was raised."""
    frames = traceback.extract_tb(exc.__traceback__)
    places = [_place(f.filename, f.lineno, f.name) for f in frames]
    ours = [p for p in places if p.startswith("app/")]
    chosen = dict.fromkeys([*ours[-1:], *places[-1:]])
    return FailureReport(
        type=clean_text(type(exc).__name__),
        where=clean_where(" > ".join(chosen)) or "unknown",
        message=clean_text(str(exc)),
        free_mb=free_memory().allocatable_mb,
    )


def clean_where(text: str) -> str:
    return re.sub(r"[^\x20-\x7e]+", "?", text)[:MAX_TEXT]
