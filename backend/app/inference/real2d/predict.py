"""The real 2D analysis (D185): detect, then locate, then name.

1. Is it a brain MRI, with its skull? Gatekeeper: probability = sigmoid(logit); a brain MRI if
   probability >= the run's threshold. Skull check (skull_check.py): a skull-stripped picture is
   refused as such when the gatekeeper finds a brain at least likely (>= 0.5), also below its strict
   threshold; otherwise the gatekeeper's own refusal stands (D188). Refused: no model runs after it.
2. Tumor or no tumor: cls4, as evaluated in cls4_colab.py:
       per model: (logits(x) + logits(torch.flip(x, [3]))) / 2   (the image and its mirror image)
       mean over the 5 models, then softmax(mean / temperature); tumor = 1 - p(no tumor)
3. Where: the outline (segment.py). 4. Both compared (presence.py).
5. Which type: the crop classifier (crop.py), only when there is an outline.
The "uncertain" threshold is not applied here: the facts card does that (contract.py).
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import numpy as np
import torch

from app.core.processing import Stopwatch
from app.inference.contract import Finding, TumorLabel
from app.inference.real2d.crop import crop_input, type_probabilities
from app.inference.real2d.loading import LoadedModels
from app.inference.real2d.manifest import ANALYZER_NAME, CLASS_ORDER, CROP_CLASS_ORDER
from app.inference.real2d.preprocess import classifier_input, gate_input
from app.inference.real2d.presence import (
    MIN_OUTLINE_PERCENT,
    TUMOR_FROM,
    Presence,
    cross_check,
)
from app.inference.real2d.segment import outline
from app.inference.real2d.skull_check import check_skull
from app.inference.real2d.slices import U8Image

# From this gatekeeper probability a skull-stripped picture is called that, not "no brain MRI"
# (D188).
LIKELY_BRAIN = 0.5


class Refusal(StrEnum):
    """Why a picture gets no facts card at all."""

    SKULL_STRIPPED = "skull_stripped"


@dataclass(frozen=True)
class Real2dResult:
    finding: Finding | None  # None exactly when refused
    # Stored with the result (analyses.model_details): the files used and the raw numbers.
    details: dict[str, Any]
    # 0/1 on the picture's grid, every outlined piece; only with a tumor that was outlined.
    mask: U8Image | None = None
    refusal: Refusal | None = None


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


def _confidence(probability: float) -> float:
    # Not rounded: rounding 0.69996 up to 0.70 would hide an uncertain result.
    return min(1.0, max(0.0, probability))


def _named(labels: tuple[TumorLabel, ...], probabilities: list[float]) -> dict[str, float]:
    return {label.value: p for label, p in zip(labels, probabilities, strict=True)}


def _device_of(network: torch.nn.Module) -> str:
    """ "cpu" or "cuda": where the network's weights are."""
    weights = next(network.parameters(), None)
    return "cpu" if weights is None else weights.device.type


def analyze_picture(models: LoadedModels, picture: U8Image) -> Real2dResult:
    watch = Stopwatch()
    with watch.step("mri_check"):
        probability = gate_probability(models.gate, gate_input(picture))
        skull = check_skull(picture)
    details: dict[str, Any] = {
        "analyzer": ANALYZER_NAME,
        "files": [record.as_json() for record in models.files],
        "gate": {"probability": probability, "threshold": models.gate_threshold},
        "skull_check": skull.as_json(),
        "presence": None,
        "outline": None,
        "classifier": None,  # the type, from the outlined tumor
        # The same list the stopwatch goes on filling (D221).
        "processing": {"device": _device_of(models.gate), "steps": watch.steps},
    }
    accepted = probability >= models.gate_threshold
    if skull.skull_stripped and probability >= min(LIKELY_BRAIN, models.gate_threshold):
        return Real2dResult(None, details, refusal=Refusal.SKULL_STRIPPED)
    if not accepted:
        return Real2dResult(Finding(is_brain_mri=False), details)

    with watch.step("tumor_check"):
        whole = ensemble_probabilities(
            models.classifiers, classifier_input(picture), models.temperature
        )
    no_tumor = whole[CLASS_ORDER.index(TumorLabel.NO_TUMOR)]
    with watch.step("outline"):
        drawn = outline(models.segmenter, picture)
    presence = cross_check(1.0 - no_tumor, drawn.largest_percent)
    if not drawn.largest_piece.any() and presence in (
        Presence.BOTH_TUMOR,
        Presence.CHECKS_DISAGREE,
    ):
        # A picture so small that nothing of the outline is left on its own grid.
        presence = cross_check(1.0 - no_tumor, 0.0)
    details["presence"] = {
        "result": presence.value,
        "tumor_probability": 1.0 - no_tumor,
        "tumor_from": TUMOR_FROM,
        # cls4's own guess of the type is in here: for the export and the audit log only (D187).
        "temperature": models.temperature,
        "probabilities": _named(CLASS_ORDER, whole),
    }
    details["outline"] = {
        "pieces": drawn.pieces,
        "area_percent": drawn.area_percent,
        "largest_piece_percent": drawn.largest_percent,
        "min_percent": MIN_OUTLINE_PERCENT,
    }
    if presence is Presence.BOTH_NO_TUMOR:
        finding = Finding(
            is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=_confidence(no_tumor)
        )
        return Real2dResult(finding, details)
    if presence is Presence.NOT_OUTLINED:
        finding = Finding(
            is_brain_mri=True, label=TumorLabel.CANNOT_DETERMINE, always_uncertain=True
        )
        return Real2dResult(finding, details)

    with watch.step("tumor_type"):
        types = type_probabilities(
            models.crop_classifiers,
            crop_input(picture, drawn.largest_piece),
            models.crop_temperature,
        )
    best = max(range(len(types)), key=types.__getitem__)
    details["classifier"] = {
        "temperature": models.crop_temperature,
        "calibrated": True,
        "probabilities": _named(CROP_CLASS_ORDER, types),
    }
    finding = Finding(
        is_brain_mri=True,
        label=CROP_CLASS_ORDER[best],
        confidence=_confidence(types[best]),
        always_uncertain=presence is Presence.CHECKS_DISAGREE,
    )
    return Real2dResult(finding, details, mask=drawn.all_pieces.astype(np.uint8))
