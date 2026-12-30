"""A stand-in for the worker's 2D inference process (app/worker/inference_client.py), so worker
and API tests do not need torch or model files. It records the pictures it was given."""

from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt
from pydantic import JsonValue

from app.inference.contract import Finding, TumorLabel
from app.inference.real2d.manifest import ANALYZER_NAME
from app.worker.errors import ErrorCode
from app.worker.inference_client import InferenceError, TwoDResult

# Every number the real pipeline stores that a page must never show (owner's rule).
CLS4_GUESS = {"glioma": 0.01, "meningioma": 0.9731, "pituitary": 0.01, "no_tumor": 0.0069}
GLIOMA = Finding(is_brain_mri=True, label=TumorLabel.GLIOMA, confidence=0.91)


def details(
    probability: float = 0.9991, finding: Finding | None = GLIOMA, presence: str | None = None
) -> dict[str, JsonValue]:
    """Shaped like app/inference/real2d/predict.py writes it."""
    return {
        "analyzer": ANALYZER_NAME,
        "files": [
            {
                "model": "gate2-resnet18",
                "version": "1",
                "file": "gate2_resnet18.zip",
                "sha256": "a" * 64,
            },
            {
                "model": "cls4-convnext-tiny",
                "version": "1",
                "file": "fold0/model.pt",
                "sha256": "b" * 64,
            },
        ],
        "gate": {"probability": probability, "threshold": 0.9975519776344299},
        "skull_check": {
            "skull_stripped": finding is None,
            "black_background": 0.99,
            "edge_ratio": 1.12,
            "dark_ring": 0.05,
        },
        "presence": None
        if finding is None or not finding.is_brain_mri
        else {
            "result": presence or _presence(finding),
            "tumor_probability": 0.9931,
            "tumor_from": 0.5,
            "temperature": 0.611,
            "probabilities": dict(CLS4_GUESS),
        },
        "outline": {
            "pieces": 1,
            "area_percent": 2.5,
            "largest_piece_percent": 2.5,
            "min_percent": 0.1,
        }
        if _typed(finding)
        else None,
        "classifier": {
            "temperature": 0.8287,
            "calibrated": True,
            "probabilities": {"glioma": 0.91, "meningioma": 0.06, "pituitary": 0.03},
        }
        if _typed(finding)
        else None,
    }


def _typed(finding: Finding | None) -> bool:
    return (
        finding is not None
        and finding.is_brain_mri
        and finding.label not in (TumorLabel.NO_TUMOR, TumorLabel.CANNOT_DETERMINE)
    )


def _presence(finding: Finding) -> str:
    if finding.label is TumorLabel.CANNOT_DETERMINE:
        return "not_outlined"
    return "both_tumor" if _typed(finding) else "both_no_tumor"


@dataclass
class FakeTwoD:
    finding: Finding | None = GLIOMA  # None: refused as skull-stripped
    error: ErrorCode | None = None
    gate_probability: float = 0.9991
    presence: str | None = None
    seen: npt.NDArray[np.uint8] | None = None  # as with ROBUST_2D_PREPROCESS=on
    pictures: list[npt.NDArray[np.uint8]] = field(default_factory=list)

    def analyze(self, picture: npt.NDArray[np.uint8]) -> TwoDResult:
        self.pictures.append(picture.copy())
        if self.error is not None:
            raise InferenceError(self.error)
        stored = details(self.gate_probability, self.finding, self.presence)
        if self.finding is None:
            return TwoDResult(
                ANALYZER_NAME, None, stored, refusal=ErrorCode.SKULL_STRIPPED, seen=self.seen
            )
        mask = None
        if _typed(self.finding):  # one pixel off the middle, so a wrong turn shows
            mask = np.zeros(picture.shape, dtype=np.uint8)
            mask[0, -1] = 1
        return TwoDResult(ANALYZER_NAME, self.finding, stored, mask=mask, seen=self.seen)
