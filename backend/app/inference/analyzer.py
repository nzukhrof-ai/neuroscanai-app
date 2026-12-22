"""The interface every analyzer implements: the mock now, the real models in Phase 3.

An analyzer runs inside the sandboxed parsing child (app/worker/child.py), on the cleaned pixels,
with the child's time and memory limits and without database, keys or secrets. It returns a
Finding (app/inference/contract.py) and, exactly when it found a tumor, a mask on the same grid as
the image. The worker turns that into the facts card; analyzers never build the card themselves,
so the contract's rules hold whatever the model does.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar

import numpy as np
import numpy.typing as npt

from app.inference.contract import Finding, TumorLabel
from app.models import InputType

FloatArray = npt.NDArray[np.float32]
MaskArray = npt.NDArray[np.uint8]


@dataclass(frozen=True)
class AnalysisInput:
    """The cleaned image as the analyzer sees it.

    `pixels` is always 3D float32. Volumes are in the closest RAS+ orientation, so the first axis
    runs from the patient's left to right. A PNG/JPEG is (rows, columns, 1) with no known
    orientation. `voxel_volume_mm3` is None when the image has no physical size (PNG/JPEG).
    """

    input_type: InputType
    pixels: FloatArray
    voxel_volume_mm3: float | None


@dataclass(frozen=True)
class AnalyzerOutput:
    finding: Finding
    # 0/1, same shape as the input pixels. Present only with a tumor; always with a tumor in a
    # 3D volume. A 2D image may have none: 2D segmentation is not trained yet (D155).
    mask: MaskArray | None


class Analyzer(ABC):
    # Stored with every analysis (analyses.model_name), at most 64 characters.
    name: ClassVar[str]
    # True for stand-ins whose results mean nothing medically; the interface says so (D85).
    is_mock: ClassVar[bool] = False

    @abstractmethod
    def analyze(self, image: AnalysisInput) -> AnalyzerOutput: ...


def check_output(image: AnalysisInput, output: AnalyzerOutput) -> None:
    """Refuse a mask that does not fit the finding or the image. Raises ValueError."""
    finding = output.finding
    tumor = finding.is_brain_mri and finding.label not in (None, TumorLabel.NO_TUMOR)
    if output.mask is None:
        if tumor and image.input_type is not InputType.IMAGE_2D:
            raise ValueError("a tumor without a mask")  # a 2D image may have none (D155)
        return
    mask = output.mask
    if not tumor:
        raise ValueError("a mask without a tumor")
    if mask.shape != image.pixels.shape or mask.dtype != np.uint8:
        raise ValueError("the mask does not match the image")
    if not mask.any() or mask.max() > 1:  # uint8, so never below 0
        raise ValueError("the mask must be 0/1 and mark at least one voxel")
