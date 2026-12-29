"""Does a 3D study show a brain? (D249; replaces "no image gate for 3D" of D183.)

The 2D gatekeeper looks at five middle axial slices of the T1C, at 40 to 60 % of the height of what
is not empty, each made into a picture exactly as a single DICOM slice is (slices.py). The study
goes on when at least 3 of the 5 score 0.5 or more.

0.5 and not the 2D threshold (0.998): that one was chosen for single pictures and refused a real
glioma study (D183). 0.5 is the gatekeeper's own middle, not a value fitted to scans. Measured in
ml/evaluation/seg3d/gate_trial.py. No real scan of another body part was tested.

It runs before every other step, on the scan as it came. On the CPU: it takes well under a second.
"""

import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import torch

from app.inference.real2d.loading import FileRecord, load_gate
from app.inference.real2d.predict import gate_probability
from app.inference.real2d.preprocess import gate_input
from app.inference.real2d.slices import U8Image, to_u8

FRACTIONS = (0.40, 0.45, 0.50, 0.55, 0.60)
THRESHOLD_3D = 0.5
SLICES_NEEDED = 3


@dataclass(frozen=True)
class Gate:
    network: torch.nn.Module
    files: tuple[FileRecord, ...]


def load_gate_3d(folder: Path | None) -> Gate:
    """GATE2_MODEL_DIR, as for 2D. Raises ModelUnavailableError: a study is never run unchecked."""
    return Gate(*load_gate(folder))


def middle_slices(t1c: npt.NDArray[np.float32]) -> list[U8Image]:
    """The pictures of a RAS volume; none when it is empty."""
    filled = np.flatnonzero((t1c != 0).any(axis=(0, 1)))
    if not filled.size:
        return []
    low, high = int(filled[0]), int(filled[-1])
    heights = [round(low + fraction * (high - low)) for fraction in FRACTIONS]
    return [np.ascontiguousarray(to_u8(np.rot90(t1c[:, :, z]))) for z in heights]


def check_brain(gate: Gate, t1c: npt.NDArray[np.float32]) -> tuple[bool, dict[str, Any]]:
    """(does it show a brain, the numbers for the stored details)"""
    scores = [gate_probability(gate.network, gate_input(p)) for p in middle_slices(t1c)]
    passed = sum(score >= THRESHOLD_3D for score in scores)
    accepted = passed >= SLICES_NEEDED
    return accepted, {
        # The middle one of the five: at least the threshold exactly when 3 of them are.
        "probability": statistics.median(scores) if scores else 0.0,
        "scores": scores,
        "threshold": THRESHOLD_3D,
        "slices_passed": passed,
        "slices_needed": SLICES_NEEDED,
        "accepted": accepted,
    }
