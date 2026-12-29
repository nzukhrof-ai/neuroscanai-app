"""The real 3D analysis: nnU-Net ensemble, cleaning, location, classifier (D171, D176, D178).

0. Is it a brain MRI? The 2D gatekeeper on five middle slices (gate.py, D249). Refused: nothing else
   runs. Then a raw scan (with skull and background) gets the brain mask step its training cases
   had: HD-BET and a 26 mm margin (brain.py, D239). A scan without its skull skips it.
1. Segmentation: nnU-Net's own preprocessing and sliding window (step 0.5, Gaussian weighting) with
   both folds. Mirroring follows INFERENCE_MIRRORING (D241): by default setting A (all 3 axes, as
   validated) on a GPU and setting C (none) on the CPU. A GPU that runs out of memory: the scan is
   run once more on the CPU; the details say so. nnU-Net's data order is (z, y, x), so the RAS
   volume is transposed and left-right is mirroring axis 2.
2. Specks under 0.1 mL removed; a whole tumor under 0.1 mL is "no tumor" (postprocess.py). Its
   confidence is 1 - the largest whole-tumor probability nnU-Net gave any voxel, so a removed piece
   the model was sure about makes the "no tumor" uncertain instead of hiding it.
3. Side and regions: the brain is aligned to the SRI24 atlas (registration.py, D240). A scan that
   already lies there is measured as it is: mask_facts (D139 to D141), the Dataset501 scheme (the
   tumor core; the whole tumor if the core is under 1 mL). Any other: placed_facts, which counts
   only what holds for every position within the alignment's error. The CGVM checker makes the same
   measurement with the stored placement. A tumor near the sella: the sella and the middle of the
   head are also found in the scan itself (sella.py, D242). No good alignment, or a file without
   orientation: cannot_verify, and the reason is stored.
4. Classifier on the 96 mm cube round the predicted tumor (classifier_input.py), the cube and its
   left-right flip, logits averaged, divided by the temperature, then softmax: calibrated (D180).

After the study the networks leave the GPU, so the report model has room there (D241).

This module imports torch and nnU-Net: only the 3D inference process imports it.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

import numpy as np
import numpy.typing as npt
import torch
from nnunetv2.inference.predict_from_raw_data import nnUNetPredictor

from app.cgvm import registration, sella
from app.cgvm.atlas import Atlas, load_atlas
from app.cgvm.mask_facts import GridError, Involvement, MaskFacts, Scheme, mask_facts
from app.cgvm.orientation import is_axis_aligned
from app.cgvm.placement import Placement, placed_facts
from app.core.failures import describe, is_out_of_memory
from app.core.memory import BOTH_STAY_GPU_MB
from app.core.processing import Stopwatch
from app.inference.contract import MAX_REGIONS, Finding, Hemisphere, Region, TumorLabel
from app.inference.real2d.loading import ModelUnavailableError, UnavailableReason
from app.inference.real3d.brain import find_brain, is_raw, with_margin
from app.inference.real3d.classifier_input import classifier_cube
from app.inference.real3d.gate import Gate, check_brain
from app.inference.real3d.loading import BrainMask, Classifier, Segmentation
from app.inference.real3d.manifest import ANALYZER_NAME, BRAIN_MARGIN_MM, CLASS_ORDER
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
SETTING_C = SegSetting("C", "2 folds, no mirroring", 2, ())

# Steps the page shows while a 3D scan runs (scans.progress_step), in this order. Removing the
# specks belongs to segmenting; side, regions and volumes to measuring.
SEGMENTING, CLASSIFYING, MEASURING = "segmenting", "classifying", "measuring"


# Stored with a result that was made without the gate: before D249, and by evaluation scripts.
IMAGE_CHECK = "No image gate for 3D; file and shape checks only."


class LocationReason:
    """Why no side or region is given for a 3D result (stored in the details, shown on the page)."""

    ORIENTATION_MISSING = "orientation_missing"
    NOT_ATLAS_GRID = "not_atlas_grid"  # results from before D240 only
    NOT_ALIGNED = "not_aligned"  # the brain could not be aligned to the atlas well enough
    POSITION_NOT_EXACT = "position_not_exact"  # aligned, but the side depends on the exact position


@dataclass(frozen=True)
class Models:
    segmentation: Segmentation
    classifier: Classifier
    brain_mask: BrainMask | None = None  # None: HDBET_MODEL_DIR is empty
    gate: Gate | None = None  # the 3D process always has one; evaluation scripts may not


@dataclass(frozen=True)
class Options:
    """INFERENCE_DEVICE and INFERENCE_MIRRORING (D241)."""

    device: str = "auto"  # auto, cpu, cuda
    mirroring: str = "auto"  # auto, on, off

    def setting(self, device: torch.device) -> SegSetting:
        gpu = device.type == "cuda"
        if self.mirroring == "off" or (self.mirroring == "auto" and not gpu):
            return SETTING_C
        return SETTING_A if gpu else SETTING_B


@dataclass(frozen=True)
class Real3dResult:
    finding: Finding
    labels: npt.NDArray[np.uint8]  # 0 background, 1 tumor core, 2 edema; all 0 without a tumor
    details: dict[str, Any]


Progress = Callable[[str], None]


def choose_device(wanted: str = "auto") -> torch.device:
    """auto: the GPU if torch can use one. cuda without a usable GPU is an error, not a silent run
    on the CPU."""
    if wanted == "cpu":
        return torch.device("cpu")
    if torch.cuda.is_available():
        return torch.device("cuda")
    if wanted == "cuda":
        raise ModelUnavailableError(UnavailableReason.DEVICE_UNAVAILABLE, ANALYZER_NAME)
    return torch.device("cpu")


def leave_gpu(models: Models) -> None:
    """The networks go back to normal memory and the GPU's is given back, for the report model."""
    parts = (models.segmentation, models.classifier, models.brain_mask)
    for part in parts:
        if part is not None and part.network is not None:
            part.network.to("cpu")
    torch.cuda.empty_cache()


def stays_on_gpu(device: torch.device) -> bool:
    """A card of 16 GB or more keeps the networks between studies: the report model fits beside them
    (D257). A smaller one is cleared after every study."""
    if device.type != "cuda":
        return False
    total = torch.cuda.get_device_properties(device).total_memory
    return total // (1024 * 1024) >= BOTH_STAY_GPU_MB


def clear_gpu(models: Models, device: torch.device) -> None:
    """After a step or a study: the working memory goes back to the card, and on a small card the
    networks leave it too."""
    if stays_on_gpu(device):
        torch.cuda.empty_cache()
    else:
        leave_gpu(models)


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


def _cannot_verify(
    reason: str, **more: Any
) -> tuple[Hemisphere, tuple[Region, ...], dict[str, Any]]:
    return Hemisphere.CANNOT_VERIFY, (), {"verified": False, "reason": reason, **more}


def location_from(
    facts: MaskFacts, **more: Any
) -> tuple[Hemisphere, tuple[Region, ...], dict[str, Any]]:
    """Side and involved regions for the facts card, from a measured outline."""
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
            **more,
        },
    )


def _location(
    labels: npt.NDArray[np.uint8],
    affine: npt.NDArray[np.float64],
    orientation_known: bool,
    atlas: Atlas | None,
    t1c: npt.NDArray[np.float32],
    brain: npt.NDArray[np.bool_],
    zooms: tuple[float, float, float],
) -> tuple[Hemisphere, tuple[Region, ...], dict[str, Any]]:
    """Side and involved regions, or cannot_verify with the reason. EmptyMaskError is not expected:
    a tumor of at least 0.1 mL was found."""
    if not orientation_known:
        return _cannot_verify(LocationReason.ORIENTATION_MISSING)
    atlas = atlas if atlas is not None else load_atlas()
    on_grid = (
        labels.shape == atlas.shape
        and bool(np.allclose(zooms, atlas.spacing_mm, atol=0.01))
        and is_axis_aligned(affine)
    )
    try:
        found = registration.align(t1c, brain, zooms, on_grid=on_grid)
    except RuntimeError as exc:
        if is_out_of_memory(exc):
            raise
        failure = describe(exc)
        return _cannot_verify(
            LocationReason.NOT_ALIGNED,
            misplaced=on_grid,
            alignment={"error": f"{failure.type}: {failure.message}"},
        )
    more: dict[str, Any] = {"alignment": found.as_json(), "misplaced": False}
    facts: MaskFacts
    if found.fits_as_stored:
        try:
            facts = mask_facts(labels, affine, Scheme.DATASET501, atlas=atlas)
        except GridError:  # on_grid was checked with the same rules
            return _cannot_verify(LocationReason.NOT_ALIGNED, **more)
    else:
        more["misplaced"] = on_grid
        placement = found.placement
        if placement is None:
            return _cannot_verify(LocationReason.NOT_ALIGNED, **more)
        placement, more["sella"] = _near_sella(t1c, labels > 0, zooms, placement, atlas)
        more["placement"] = placement.as_json()
        facts = placed_facts(labels, affine, Scheme.DATASET501, placement, atlas=atlas)
        if facts.side is Hemisphere.CANNOT_VERIFY:
            return _cannot_verify(LocationReason.POSITION_NOT_EXACT, **more)
    return location_from(facts, **more)


def _near_sella(
    t1c: npt.NDArray[np.float32],
    tumor: npt.NDArray[np.bool_],
    zooms: tuple[float, float, float],
    placement: Placement,
    atlas: Atlas,
) -> tuple[Placement, dict[str, Any] | None]:
    """The placement, with the closer one round the sella when there is one, and its numbers. A
    failure costs only that closer answer, never the result; it is kept in the details."""
    try:
        fit = sella.locate(t1c, tumor, zooms, placement, atlas=atlas)
    except (MemoryError, RuntimeError) as exc:
        failure = describe(exc)
        return placement, {"used": False, "error": f"{failure.type}: {failure.message}"}
    if fit is None:
        return placement, None
    return replace(placement, sella=fit.placement), fit.as_json()


def analyze_study(
    models: Models,
    t1c: npt.NDArray[np.float32],
    t2: npt.NDArray[np.float32],
    affine: npt.NDArray[np.float64],
    orientation_known: bool,
    progress: Progress = lambda step: None,
    options: Options | None = None,
    atlas: Atlas | None = None,
) -> Real3dResult:
    """One study; afterwards the GPU is cleared, also after an error. Only a card of 16 GB or more
    keeps the networks (`clear_gpu`)."""
    options = options or Options()
    device = choose_device(options.device)
    try:
        return _analyze(
            models, t1c, t2, affine, orientation_known, progress, device, options, atlas
        )
    finally:
        if device.type == "cuda":
            clear_gpu(models, device)


def _analyze(
    models: Models,
    t1c: npt.NDArray[np.float32],
    t2: npt.NDArray[np.float32],
    affine: npt.NDArray[np.float64],
    orientation_known: bool,
    progress: Progress,
    device: torch.device,
    options: Options,
    atlas: Atlas | None,
) -> Real3dResult:
    """The study on the T1C's grid (both volumes RAS, as the parsing child cleaned them)."""
    if t1c.ndim != 3 or t1c.shape != t2.shape:
        raise ValueError("the T1C and the T2 must be 3D volumes on the same grid")
    zooms = tuple(float(z) for z in np.linalg.norm(affine[:3, :3], axis=0))
    zooms3 = (zooms[0], zooms[1], zooms[2])
    setting = options.setting(device)
    note: str | None = None
    watch = Stopwatch()

    gate: dict[str, Any] | None = None
    if models.gate is not None:
        started = time.perf_counter()
        accepted, gate = check_brain(models.gate, t1c)
        watch.add("brain_check", time.perf_counter() - started)
        if not accepted:
            refused: dict[str, Any] = {
                "analyzer": ANALYZER_NAME,
                "files": [r.as_json() for r in models.gate.files],
                "gate": gate,
                "processing": {"device": "cpu", "steps": watch.steps},
            }
            nothing = np.zeros(t1c.shape, dtype=np.uint8)
            return Real3dResult(Finding(is_brain_mri=False), nothing, refused)

    progress(SEGMENTING)
    brain: npt.NDArray[np.bool_] = t1c != 0
    brain_details: dict[str, Any] = {"used": False}
    if is_raw(t1c, voxel_ml(zooms3)):
        if models.brain_mask is None:
            raise ModelUnavailableError(UnavailableReason.NOT_CONFIGURED, "hd-bet")
        started = time.perf_counter()
        axes = setting.mirroring_axes
        try:
            brain = find_brain(models.brain_mask, t1c, zooms3, device, axes)
        except RuntimeError as exc:
            if device.type != "cuda" or not is_out_of_memory(exc):
                raise
            leave_gpu(models)
            device, note = torch.device("cpu"), "gpu_out_of_memory"
            setting = options.setting(device)
            brain = find_brain(models.brain_mask, t1c, zooms3, device, setting.mirroring_axes)
        if device.type == "cuda":
            clear_gpu(models, device)  # room for the outline on a 4 GB card
        kept = with_margin(brain, zooms3, BRAIN_MARGIN_MM)
        t1c, t2 = t1c * kept, t2 * kept
        brain_details = {
            "used": True,
            "margin_mm": BRAIN_MARGIN_MM,
            "brain_ml": round(int(brain.sum()) * voxel_ml(zooms3)),
            "kept_ml": round(int(kept.sum()) * voxel_ml(zooms3)),
        }
        watch.add("brain_mask", time.perf_counter() - started)

    started = time.perf_counter()
    try:
        raw, top_probability = segment(models.segmentation, t1c, t2, zooms3, setting, device)
    except RuntimeError as exc:
        if device.type != "cuda" or not is_out_of_memory(exc):
            raise
        leave_gpu(models)
        device, note = torch.device("cpu"), "gpu_out_of_memory"
        setting = options.setting(device)
        raw, top_probability = segment(models.segmentation, t1c, t2, zooms3, setting, device)
    seconds = time.perf_counter() - started

    cleaned = remove_specks(raw, voxel_ml(zooms3))  # part of "segmenting" on the page
    watch.add("outline", time.perf_counter() - started)
    files = (*models.segmentation.files, *models.classifier.files)
    if models.brain_mask is not None and brain_details["used"]:
        files += models.brain_mask.files
    if models.gate is not None:
        files += models.gate.files
    details: dict[str, Any] = {
        "analyzer": ANALYZER_NAME,
        "files": [r.as_json() for r in files],
        "brain_mask": brain_details,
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
        "gate": gate,
        "image_check": IMAGE_CHECK if gate is None else None,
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
        if device.type != "cuda" or not is_out_of_memory(exc):
            raise
        leave_gpu(models)
        probabilities = classify(models.classifier, cube, torch.device("cpu"))
        details["segmentation"]["note"] = note or "gpu_out_of_memory_classifier"
    watch.add("tumor_type", time.perf_counter() - started)
    progress(MEASURING)
    with watch.step("location"):
        hemisphere, regions, location = _location(
            cleaned.labels, affine, orientation_known, atlas, t1c, brain, zooms3
        )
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
