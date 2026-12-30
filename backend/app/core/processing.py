"""The processing record (D221): which steps ran, how long each took, with which model files and on
which processor. Kept with the result (`analyses.model_details["processing"]`, `reports.processing`)
for the data export, and as one short line in the audit log. Never shown on a clinical page."""

import hashlib
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

# In the words of the audit log; the keys are what is stored.
STEP_NAMES = {
    "reading_files": "reading files",
    "prepare_image": "preparing the image",
    "mri_check": "MRI check",
    "tumor_check": "tumor check",
    "brain_check": "MRI check",
    "brain_mask": "brain mask",
    "outline": "outline",
    "tumor_type": "tumor type",
    "location": "side and regions",
    "facts": "facts",
    "model_3d": "3D model",
    "writing": "writing report",
    "checking": "checking claims",
}


class Stopwatch:
    """Collects the time of each step, in the order they ran."""

    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            self.add(name, time.perf_counter() - started)

    def add(self, name: str, seconds: float) -> None:
        self.steps.append({"step": name, "seconds": round(seconds, 2)})


def times_text(steps: object) -> str | None:
    """ "MRI check 0.4 s, outline 1.2 s". Text, because the log's hashes allow no floating point."""
    if not isinstance(steps, list):
        return None
    parts = [
        f"{STEP_NAMES.get(str(s.get('step')), str(s.get('step')))} {s.get('seconds')} s"
        for s in steps
        if isinstance(s, dict)
    ]
    return ", ".join(parts) or None


def combined_sha256(files: object) -> str | None:
    """One short checksum over all model files of a run, for the audit log: the same models give the
    same value. The checksum of each file is in the stored record."""
    if not isinstance(files, Iterable) or isinstance(files, str | bytes | Mapping):
        return None
    sums = sorted(str(f["sha256"]) for f in files if isinstance(f, Mapping) and f.get("sha256"))
    return hashlib.sha256("\n".join(sums).encode("ascii")).hexdigest()[:16] if sums else None
