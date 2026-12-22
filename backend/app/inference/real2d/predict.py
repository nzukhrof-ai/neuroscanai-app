"""The real 2D analysis: gatekeeper first, then the classifier ensemble (D152, D153).

Gatekeeper: probability = sigmoid(logit); a brain MRI if probability >= the run's threshold.
Classifier, as evaluated in cls4_colab.py:
    per model: (logits(x) + logits(torch.flip(x, [3]))) / 2   (the image and its mirror image)
    mean over the 5 models, then softmax(mean / temperature)
    label = the most probable class, confidence = its probability.
The "uncertain" flag is not set here: the facts card applies UNCERTAIN_THRESHOLD (contract.py).
2D has no outline yet (D155): there is never a mask.
"""

from dataclasses import dataclass
from typing import Any

import torch

from app.inference.contract import Finding
from app.inference.real2d.loading import LoadedModels
from app.inference.real2d.manifest import ANALYZER_NAME, CLASS_ORDER
from app.inference.real2d.preprocess import classifier_input, gate_input
from app.inference.real2d.slices import U8Image


@dataclass(frozen=True)
class Real2dResult:
    finding: Finding
    # Stored with the result (analyses.model_details): the files used and the raw numbers.
    details: dict[str, Any]


def gate_probability(gate: torch.nn.Module, x: torch.Tensor) -> float:
    with torch.inference_mode():
        logit = gate(x)
    if logit.shape != (1, 1):
        raise ValueError("the gatekeeper must give one logit")
    return float(torch.sigmoid(logit)[0, 0])


def ensemble_probabilities(
    models: tuple[torch.nn.Module, ...], x: torch.Tensor, temperature: float
) -> list[float]:
    if not models or temperature <= 0:
        raise ValueError("need at least one model and a positive temperature")
    with torch.inference_mode():
        mirrored = torch.flip(x, [3])  # width, as in training
        per_model = [(model(x) + model(mirrored)) / 2 for model in models]
        logits = torch.stack(per_model).mean(dim=0)
        if logits.shape != (1, len(CLASS_ORDER)):
            raise ValueError("the classifier must give one logit per class")
        probabilities = torch.softmax(logits / temperature, dim=1)[0]
    return [float(p) for p in probabilities]


def analyze_picture(models: LoadedModels, picture: U8Image) -> Real2dResult:
    probability = gate_probability(models.gate, gate_input(picture))
    is_brain = probability >= models.gate_threshold
    details: dict[str, Any] = {
        "analyzer": ANALYZER_NAME,
        "files": [record.as_json() for record in models.files],
        "gate": {"probability": probability, "threshold": models.gate_threshold},
        "classifier": None,
    }
    if not is_brain:
        return Real2dResult(Finding(is_brain_mri=False), details)

    probabilities = ensemble_probabilities(
        models.classifiers, classifier_input(picture), models.temperature
    )
    best = max(range(len(probabilities)), key=probabilities.__getitem__)
    details["classifier"] = {
        "temperature": models.temperature,
        "probabilities": {
            label.value: p for label, p in zip(CLASS_ORDER, probabilities, strict=True)
        },
    }
    # Not rounded: rounding 0.69996 up to 0.70 would hide an uncertain result.
    confidence = min(1.0, max(0.0, probabilities[best]))
    finding = Finding(is_brain_mri=True, label=CLASS_ORDER[best], confidence=confidence)
    return Real2dResult(finding, details)
