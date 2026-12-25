"""The real 3D analysis: nnU-Net ensemble, cleaning, location, classifier (D171, D176, D178).

1. Segmentation: nnU-Net's own preprocessing and sliding window (step 0.5, Gaussian weighting) with
   both folds. Setting A (mirroring on all 3 axes, as validated) on a GPU, setting B (left-right
   mirroring only, about 6 min on this laptop, D174) on the CPU. A GPU that runs out of memory: the
   scan is run once more on the CPU with setting B; the details say so. nnU-Net's data order is
   (z, y, x), so the RAS volume is transposed and left-right is mirroring axis 2.
2. Specks under 0.1 mL removed; a whole tumor under 0.1 mL is "no tumor" (postprocess.py). Its
   confidence is 1 - the largest whole-tumor probability nnU-Net gave any voxel, so a removed piece
   the model was sure about makes the "no tumor" uncertain instead of hiding it.
3. Side and regions: mask_facts on the SRI24 grid (D139 to D141), the Dataset501 scheme (the
   tumor core; the whole tumor if the core is under 1 mL), the same measurement the CGVM checker
   makes. Another grid, or a file without orientation: cannot_verify, and the reason is stored.
4. Classifier on the 96 mm cube round the predicted tumor (classifier_input.py), the cube and its
   left-right flip, logits averaged, divided by the temperature, then softmax: calibrated (D180).

This module imports torch and nnU-Net: only the 3D inference process imports it.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt
import torch
from nnunetv2.inference.predict_from_raw_data import nnUNetPredictor

from app.cgvm.atlas import Atlas
from app.cgvm.mask_facts import EmptyMaskError, GridError, Involvement, Scheme, mask_facts
from app.core.processing import Stopwatch
from app.inference.contract import MAX_REGIONS, Finding, Hemisphere, Region, TumorLabel
from app.inference.real3d.classifier_input import classifier_cube
from app.inference.real3d.loading import Classifier, Segmentation
from app.inference.real3d.manifest import ANALYZER_NAME, CLASS_ORDER
from app.inference.real3d.postprocess import (
    MIN_PIECE_ML,
    MIN_TUMOR_ML,
    remove_specks,
    voxel_ml,
)


@dataclass(frozen=True)
class SegSetting:
    key: str
    description: str
    folds: int
    mirroring_axes: tuple[int, ...]  # nnU-Net order (z, y, x): 2 is left-right


SETTING_A = SegSetting("A", "2 folds, mirroring on 3 axes (as validated)", 2, (0, 1, 2))
SETTING_B = SegSetting("B", "2 folds, left-right mirroring", 2, (2,))

# Steps the page shows while a 3D scan runs (scans.progress_step), in this order. Removing the
# specks belongs to segmenting; side, regions and volumes to measuring.
SEGMENTING, CLASSIFYING, MEASURING = "segmenting", "classifying", "measuring"


# The 2D gatekeeper refused a real glioma case in the trial on 3D scans, so it is not used (D183).
IMAGE_CHECK = "No image gate for 3D; file and shape checks only."


class LocationReason:
    """Why no side or region is given for a 3D result (stored in the details, shown on the page)."""

    ORIENTATION_MISSING = "orientation_missing"
    NOT_ATLAS_GRID = "not_atlas_grid"


@dataclass(frozen=True)
class Models:
    segmentation: Segmentation
    classifier: Classifier


@dataclass(frozen=True)
class Real3dResult:
    finding: Finding
    labels: npt.NDArray[np.uint8]  # 0 background, 1 tumor core, 2 edema; all 0 without a tumor
    details: dict[str, Any]


Progress = Callable[[str], None]


def choose_device() -> torch.device:
    return torch.device("cuda") if torch.cuda.is_available() else torch.device("cpu")


def _predictor(model: Segmentation, setting: SegSetting, device: torch.device) -> nnUNetPredictor:
    predictor = nnUNetPredictor(
        tile_step_size=0.5,
        use_gaussian=True,
        use_mirroring=bool(setting.mirroring_axes),
        perform_everything_on_device=device.type == "cuda",
        device=device,
        verbose=False,
        allow_tqdm=False,
    )
    predictor.manual_initialization(
        model.network.to(device),
        model.plans_manager,
        model.configuration_manager,
        list(model.fold_weights[: setting.folds]),
        model.dataset_json,
        model.trainer_name,
        setting.mirroring_axes or None,
    )
    return predictor


def whole_tumor_channel(model: Segmentation) -> int:
    """Which probability channel is the whole tumor (the region of labels 1 and 2)."""
    regions = model.plans_manager.get_label_manager(model.dataset_json).foreground_regions
    for index, region in enumerate(regions):
        members = {region} if isinstance(region, int) else set(region)
        if members == {1, 2}:
            return index
    raise ValueError("the segmentation has no whole-tumor region")


def segment(
    model: Segmentation,
    t1c: npt.NDArray[np.float32],
    t2: npt.NDArray[np.float32],
    zooms: tuple[float, float, float],
    setting: SegSetting,
    device: torch.device,
) -> tuple[npt.NDArray[np.uint8], float]:
    """(label map in RAS order x, y, z; the largest whole-tumor probability of any voxel)."""
    data = np.stack([t1c.transpose(2, 1, 0), t2.transpose(2, 1, 0)]).astype(np.float32)
    properties = {"spacing": [float(z) for z in zooms[::-1]]}
    predictor = _predictor(model, setting, device)
    seg, probabilities = predictor.predict_single_npy_array(
        data, properties, save_or_return_probabilities=True
    )
    whole = np.asarray(probabilities[whole_tumor_channel(model)], dtype=np.float32)
    labels = np.asarray(seg).transpose(2, 1, 0)
    if labels.shape != t1c.shape:
        raise ValueError("the segmentation does not match the image")
    return np.ascontiguousarray(labels, dtype=np.uint8), float(whole.max(initial=0.0))


def _is_out_of_memory(exc: BaseException) -> bool:
    return isinstance(exc, torch.cuda.OutOfMemoryError) or "out of memory" in str(exc).lower()


def classify(
    classifier: Classifier, cube: npt.NDArray[np.float32], device: torch.device
) -> list[float]:
    """As training's predict(): (model(x) + model(x.flip(2))) / 2; then softmax(logits / T), with
    the temperature fitted on logits averaged in this same way (D180)."""
    x = torch.from_numpy(cube)[None, None].to(device)
    with torch.inference_mode():
        net = classifier.network.to(device)
        logits = (net(x) + net(x.flip(2))) / 2  # dim 2 = the first spatial axis, left-right
        if logits.shape != (1, len(CLASS_ORDER)):
            raise ValueError("the classifier must give one logit per class")
        probabilities = torch.softmax(logits.float() / classifier.temperature, 1)[0].cpu()
    return [float(p) for p in probabilities]


def _location(
    labels: npt.NDArray[np.uint8],
    affine: npt.NDArray[np.float64],
    orientation_known: bool,
    atlas: Atlas | None,
) -> tuple[Hemisphere, tuple[Region, ...], dict[str, Any]]:
    """Side and involved regions from mask_facts, or cannot_verify with the reason."""
    if not orientation_known:
        return (
            Hemisphere.CANNOT_VERIFY,
            (),
            {"verified": False, "reason": LocationReason.ORIENTATION_MISSING},
        )
    try:
        facts = mask_facts(labels, affine, Scheme.DATASET501, atlas=atlas)
    except GridError:
        return (
            Hemisphere.CANNOT_VERIFY,
            (),
            {"verified": False, "reason": LocationReason.NOT_ATLAS_GRID},
        )
    except EmptyMaskError:  # not expected: a tumor of at least 0.1 mL was found
        raise
    involved = sorted(
        (r for r in facts.regions if r.overall.status is Involvement.INVOLVED),
        key=lambda r: -r.overall.fraction,
    )
    # The card holds at most MAX_REGIONS: the ones with the largest share of the tumor.
    kept = involved[:MAX_REGIONS]
    regions = tuple(sorted((r.region for r in kept), key=list(Region).index))
    if facts.side is Hemisphere.CANNOT_VERIFY:
        regions = ()  # the contract: no regions without a side
    return (
        facts.side,
        regions,
        {
            "verified": True,
            "reason": None,
            "part": facts.part.value,
            "part_note": facts.part_note,
            "regions_left_out": max(0, len(involved) - MAX_REGIONS),
        },
    )


def analyze_study(
    models: Models,
    t1c: npt.NDArray[np.float32],
    t2: npt.NDArray[np.float32],
    affine: npt.NDArray[np.float64],
    orientation_known: bool,
    progress: Progress = lambda step: None,
    device: torch.device | None = None,
    atlas: Atlas | None = None,
) -> Real3dResult:
    """The study on the T1C's grid (both volumes RAS, as the parsing child cleaned them)."""
    if t1c.ndim != 3 or t1c.shape != t2.shape:
        raise ValueError("the T1C and the T2 must be 3D volumes on the same grid")
    zooms = tuple(float(z) for z in np.linalg.norm(affine[:3, :3], axis=0))
    zooms3 = (zooms[0], zooms[1], zooms[2])
    device = device or choose_device()
    setting = SETTING_A if device.type == "cuda" else SETTING_B
    note: str | None = None

    progress(SEGMENTING)
    started = time.perf_counter()
    try:
        raw, top_probability = segment(models.segmentation, t1c, t2, zooms3, setting, device)
    except RuntimeError as exc:
        if device.type != "cuda" or not _is_out_of_memory(exc):
            raise
        torch.cuda.empty_cache()
        device, setting, note = torch.device("cpu"), SETTING_B, "gpu_out_of_memory"
        raw, top_probability = segment(models.segmentation, t1c, t2, zooms3, setting, device)
    seconds = time.perf_counter() - started

    cleaned = remove_specks(raw, voxel_ml(zooms3))  # part of "segmenting" on the page
    watch = Stopwatch()
    watch.add("outline", time.perf_counter() - started)
    details: dict[str, Any] = {
        "analyzer": ANALYZER_NAME,
        "files": [r.as_json() for r in (*models.segmentation.files, *models.classifier.files)],
        "segmentation": {
            "setting": setting.key,
            "description": setting.description,
            "folds": setting.folds,
            "mirroring_axes": list(setting.mirroring_axes),
            "device": device.type,
            "note": note,
            "seconds": round(seconds, 1),
            "max_whole_tumor_probability": round(top_probability, 4),
        },
        "cleaning": {
            "min_piece_ml": MIN_PIECE_ML,
            "min_tumor_ml": MIN_TUMOR_ML,
            "pieces_removed": cleaned.pieces_removed,
            "removed_ml": round(cleaned.removed_ml, 3),
        },
        "volumes": {
            "tumor_core_ml": round(cleaned.tumor_core_ml, 2),
            "whole_tumor_ml": round(cleaned.whole_tumor_ml, 2),
        },
        "location": None,
        "classifier": None,
        "gate": None,
        "image_check": IMAGE_CHECK,
        # The same list the stopwatch goes on filling (D221).
        "processing": {"device": device.type, "steps": watch.steps},
    }
    if not cleaned.tumor_found:
        confidence = min(1.0, max(0.0, 1.0 - top_probability))
        finding = Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=confidence)
        details["no_tumor_confidence"] = "1 - largest whole-tumor probability of any voxel"
        return Real3dResult(finding, np.zeros_like(cleaned.labels), details)

    progress(CLASSIFYING)
    started = time.perf_counter()
    cube = classifier_cube(t1c, cleaned.labels > 0, zooms3)
    try:
        probabilities = classify(models.classifier, cube, device)
    except RuntimeError as exc:
        if device.type != "cuda" or not _is_out_of_memory(exc):
            raise
        torch.cuda.empty_cache()
        probabilities = classify(models.classifier, cube, torch.device("cpu"))
        details["segmentation"]["note"] = note or "gpu_out_of_memory_classifier"
    watch.add("tumor_type", time.perf_counter() - started)
    progress(MEASURING)
    with watch.step("location"):
        hemisphere, regions, location = _location(cleaned.labels, affine, orientation_known, atlas)
    details["location"] = location

    best = max(range(len(probabilities)), key=probabilities.__getitem__)
    details["classifier"] = {
        "probabilities": {
            label.value: p for label, p in zip(CLASS_ORDER, probabilities, strict=True)
        },
        "calibrated": True,
        "temperature": models.classifier.temperature,
        "input": "96 mm cube round the predicted tumor, tumor + 5 voxels kept, left-right flip TTA",
    }
    finding = Finding(
        is_brain_mri=True,
        label=CLASS_ORDER[best],
        confidence=min(1.0, max(0.0, probabilities[best])),  # not rounded (D153)
        hemisphere=hemisphere,
        regions=regions,
        volume_ml=round(cleaned.tumor_core_ml, 1),
    )
    return Real3dResult(finding, cleaned.labels, details)
