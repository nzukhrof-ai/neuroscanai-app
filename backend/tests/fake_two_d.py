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

GLIOMA = Finding(is_brain_mri=True, label=TumorLabel.GLIOMA, confidence=0.91)


def details(probability: float = 0.9991) -> dict[str, JsonValue]:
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
        "classifier": None,
    }


@dataclass
class FakeTwoD:
    finding: Finding = GLIOMA
    error: ErrorCode | None = None
    gate_probability: float = 0.9991
    pictures: list[npt.NDArray[np.uint8]] = field(default_factory=list)

    def analyze(self, picture: npt.NDArray[np.uint8]) -> TwoDResult:
        self.pictures.append(picture.copy())
        if self.error is not None:
            raise InferenceError(self.error)
        return TwoDResult(ANALYZER_NAME, self.finding, details(self.gate_probability))
