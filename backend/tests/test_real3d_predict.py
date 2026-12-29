"""The real 3D analysis without the real models (D178): cleaning, classifier input, location,
settings and the GPU fallback. nnU-Net and the classifier are replaced by fakes; the small made-up
atlas of the mask-facts tests stands in for SRI24. Synthetic volumes only."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import numpy.typing as npt
import pytest
import torch
from scipy import ndimage

from app.cgvm import registration, sella
from app.cgvm.registration import Alignment
from app.inference.analyzer import AnalysisInput
from app.inference.contract import Finding, Hemisphere, Region, TumorLabel
from app.inference.real2d.loading import ModelUnavailableError, UnavailableReason
from app.inference.real2d.slices import model_slice
from app.inference.real3d import predict
from app.inference.real3d.classifier_input import CUBE, classifier_cube
from app.inference.real3d.gate import (
    THRESHOLD_3D,
    Gate,
    check_brain,
    load_gate_3d,
    middle_slices,
)
from app.inference.real3d.loading import Classifier
from app.inference.real3d.postprocess import MIN_PIECE_ML, remove_specks, voxel_ml
from app.models import InputType
from tests.test_cgvm_mask_facts import ATLAS, LEFT_FRONT, SHAPE, box

# ------------------------------------------------------------------ cleaning (postprocess.py)


def test_specks_under_a_tenth_of_a_ml_are_removed_core_and_edema_alike() -> None:
    labels = np.zeros((40, 40, 40), dtype=np.uint8)
    labels[5:15, 5:15, 5:15] = 2  # 1 mL of edema
    labels[8:12, 8:12, 8:12] = 1  # with a core inside
    labels[30:33, 30:33, 30:32] = 1  # 18 voxels = 0.018 mL: a speck
    labels[30, 35, 35] = 2  # one voxel of edema
    cleaned = remove_specks(labels, 0.001)
    assert cleaned.pieces_removed == 2
    assert cleaned.removed_ml == pytest.approx(0.019)
    assert cleaned.labels[30:33, 30:33, 30:32].sum() == 0 and cleaned.labels[30, 35, 35] == 0
    assert cleaned.tumor_core_ml == pytest.approx(0.064)
    assert cleaned.whole_tumor_ml == pytest.approx(1.0)
    assert cleaned.tumor_found


def test_pieces_touching_at_a_corner_are_one_piece() -> None:
    labels = np.zeros((20, 20, 20), dtype=np.uint8)
    labels[2:7, 2:7, 2:6] = 1  # 100 voxels = 0.1 mL at 1 mm: kept (not under 0.1)
    labels[7, 7, 6] = 2  # touches only at a corner: part of the same piece
    cleaned = remove_specks(labels, 0.001)
    assert cleaned.pieces_removed == 0 and cleaned.labels[7, 7, 6] == 2


def test_a_whole_tumor_under_a_tenth_of_a_ml_is_no_tumor() -> None:
    labels = np.zeros((20, 20, 20), dtype=np.uint8)
    labels[2:6, 2:6, 2:5] = 1  # 48 voxels at 2 x 1 x 1 mm = 0.096 mL
    cleaned = remove_specks(labels, voxel_ml((2.0, 1.0, 1.0)))
    assert not cleaned.tumor_found and not cleaned.labels.any()
    assert MIN_PIECE_ML == 0.1


@pytest.mark.parametrize("bad", [3, 4])
def test_labels_other_than_core_and_edema_are_refused(bad: int) -> None:
    labels = np.zeros((5, 5, 5), dtype=np.uint8)
    labels[1, 1, 1] = bad
    with pytest.raises(ValueError, match="not tumor core"):
        remove_specks(labels, 0.001)


# ------------------------------------------------------------------ classifier input


def _training_cube(
    v: npt.NDArray[np.float32], m: npt.NDArray[np.float32], zooms: tuple[float, float, float]
) -> npt.NDArray[np.float32]:
    """ml/training/cls3d_train_tumoronly.py prep_case + DS.__getitem__ (no augmentation,
    NSA_TUMOR_ONLY=5), line by line, on arrays already in RAS order."""
    z = np.array(zooms, float)
    if np.abs(z - 1).max() > 0.05:
        v = ndimage.zoom(v, z, order=1)
        m = ndimage.zoom(m, z, order=0)
    brain = v > 0
    v = (v - v[brain].mean()) / (v[brain].std() + 1e-6) * brain
    c = np.round(np.argwhere(m > 0).mean(0)).astype(int)
    h = 112 // 2
    pad = [(h, h)] * 3
    v, m = np.pad(v, pad), np.pad(m, pad)
    c = c + h
    sl = tuple(slice(ci - h, ci + h) for ci in c)
    x, mk = v[sl].astype(np.float16).astype(np.float32), m[sl].astype(np.uint8)
    o = np.full(3, (112 - 96) // 2)
    sl = tuple(slice(k, k + 96) for k in o)
    x, mk = x[sl], mk[sl]
    out: npt.NDArray[np.float32] = x * ndimage.binary_dilation(mk > 0, iterations=5)
    return out


def _volume(shape: tuple[int, int, int], seed: int = 0) -> npt.NDArray[np.float32]:
    rng = np.random.default_rng(seed)
    v = rng.normal(300, 60, shape).astype(np.float32)
    v[:4] = 0  # background outside the brain
    return np.clip(v, 0, None)


@pytest.mark.parametrize("zooms", [(1.0, 1.0, 1.0), (1.02, 0.97, 1.04), (1.2, 1.2, 2.0)])
def test_the_classifier_input_is_the_training_scripts(zooms: tuple[float, float, float]) -> None:
    v = _volume((70, 80, 60))
    mask = np.zeros(v.shape, dtype=bool)
    mask[30:45, 20:30, 25:40] = True
    ours = classifier_cube(v, mask, zooms)
    theirs = _training_cube(v.copy(), mask.astype(np.float32), zooms)
    assert ours.shape == (CUBE, CUBE, CUBE) and ours.dtype == np.float32
    np.testing.assert_array_equal(ours, theirs)


def test_outside_the_tumor_and_five_voxels_is_zero() -> None:
    v = _volume((120, 120, 120))
    mask = np.zeros(v.shape, dtype=bool)
    mask[58:62, 58:62, 58:62] = True
    cube = classifier_cube(v, mask, (1.0, 1.0, 1.0))
    # the tumor's 4 x 4 x 4 voxels grown by 5 steps along the axes: nothing else may be kept
    allowed = ndimage.binary_dilation(np.pad(np.ones((4, 4, 4), bool), 46), iterations=5)
    assert not cube[~allowed].any()
    centre = cube[46:50, 46:50, 46:50]
    assert np.count_nonzero(centre) == centre.size  # the tumor itself is kept
    assert not cube[:30].any() and not cube[70:].any()  # far from it: 0


def test_an_empty_mask_has_no_cube() -> None:
    with pytest.raises(ValueError, match="no tumor voxel"):
        classifier_cube(_volume((10, 10, 10)), np.zeros((10, 10, 10), dtype=bool), (1, 1, 1))


# ------------------------------------------------------------------ calibration (D180)


def test_the_mean_of_both_logits_is_divided_by_the_temperature_before_softmax() -> None:
    class Network(torch.nn.Module):
        """Other logits for the flipped cube, so a softmax taken before the mean would show."""

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            flipped = bool(x[0, 0, 0, 0, 0] == 0)
            return torch.tensor([[1.0, 5.0, 0.0]] if flipped else [[3.0, 1.0, 0.0]])

    cube = np.zeros((4, 4, 4), dtype=np.float32)
    cube[0] = 1  # the left-right flip moves this to the other end
    classifier = Classifier(network=Network(), temperature=0.5, files=())
    probabilities = predict.classify(classifier, cube, torch.device("cpu"))
    expected = np.exp(np.array([2.0, 3.0, 0.0]) / 0.5)
    assert probabilities == pytest.approx(list(expected / expected.sum()), rel=1e-5)


# ------------------------------------------------------------------ analyze_study with fakes


class Fakes:
    """nnU-Net and the classifier replaced: segment() returns `labels` (and `top` as the largest
    whole-tumor probability), classify() the given probabilities; the calls are recorded."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        labels: npt.NDArray[np.uint8],
        top: float = 0.99,
        probabilities: tuple[float, float, float] = (0.8, 0.15, 0.05),
        fail_first_on_gpu: bool = False,
        alignment: Alignment | Exception | None = None,
    ) -> None:
        self.segment_calls: list[tuple[str, str]] = []
        self.classify_calls = 0
        self.fail_first = fail_first_on_gpu

        def segment(model: Any, t1c: Any, t2: Any, zooms: Any, setting: Any, device: Any) -> Any:
            self.segment_calls.append((setting.key, device.type))
            if self.fail_first and device.type == "cuda":
                self.fail_first = False
                raise torch.cuda.OutOfMemoryError("CUDA out of memory. Tried to allocate 2 GiB")
            return labels.copy(), top

        def classify(classifier: Any, cube: Any, device: Any) -> list[float]:
            self.classify_calls += 1
            assert cube.shape == (CUBE, CUBE, CUBE)
            return list(probabilities)

        def align(t1c: Any, brain: Any, zooms: Any, *, on_grid: bool) -> Alignment:
            """The scan lies on the atlas as it is, unless the test says otherwise."""
            if isinstance(alignment, Exception):
                raise alignment
            return alignment or lying(as_stored=0.95 if on_grid else None)

        monkeypatch.setattr(predict, "segment", segment)
        monkeypatch.setattr(predict, "classify", classify)
        monkeypatch.setattr(registration, "align", align)
        monkeypatch.setattr(predict, "leave_gpu", lambda models: None)
        monkeypatch.setattr(predict, "stays_on_gpu", lambda device: False)  # a small card
        monkeypatch.setattr(torch.cuda, "is_available", lambda: True)


def lying(
    *,
    as_stored: float | None = None,
    overlap: float = 0.95,
    shift: tuple[int, int, int] = (0, 0, 0),
) -> Alignment:
    matrix = np.eye(4)[:3]
    matrix[:, 3] = shift
    return Alignment(matrix, overlap, as_stored, disagreement_mm=1.0, scale=1.0)


class _Files:
    files: tuple[Any, ...] = ()
    network = None
    temperature = 0.7584


MODELS = predict.Models(segmentation=_Files(), classifier=_Files())  # type: ignore[arg-type]
EYE = np.eye(4)


def run(labels: npt.NDArray[np.uint8], **kwargs: Any) -> predict.Real3dResult:
    image = _volume(labels.shape)
    steps: list[str] = []
    result = predict.analyze_study(
        MODELS,
        image,
        image,
        kwargs.pop("affine", EYE),
        kwargs.pop("orientation_known", True),
        progress=steps.append,
        options=predict.Options(kwargs.pop("device", "cpu"), kwargs.pop("mirroring", "auto")),
        atlas=kwargs.pop("atlas", ATLAS),
    )
    result.details["_steps"] = steps
    return result


def left_frontal() -> npt.NDArray[np.uint8]:
    labels = box(np.zeros(SHAPE, dtype=np.int16), *LEFT_FRONT, value=2).astype(np.uint8)
    labels[12:18, 37:43, 12:18] = 1  # a core inside the edema
    return labels


def test_a_tumor_gets_type_side_regions_and_the_core_volume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fakes = Fakes(monkeypatch, left_frontal())
    result = run(left_frontal())
    finding = result.finding
    assert finding.label is TumorLabel.GLIOMA and finding.confidence == pytest.approx(0.8)
    assert finding.hemisphere is Hemisphere.LEFT
    assert Region.FRONTAL_LOBE in finding.regions
    assert finding.volume_ml == 0.2  # the tumor core: 216 voxels at 1 mm
    assert result.details["volumes"] == {"tumor_core_ml": 0.22, "whole_tumor_ml": 1.0}
    assert result.details["segmentation"]["setting"] == "C"  # the CPU default (D241)
    assert result.details["brain_mask"] == {"used": False}
    assert result.details["gate"] is None  # these models have none (evaluation scripts)
    assert result.details["image_check"] == "No image gate for 3D; file and shape checks only."
    assert result.details["location"]["verified"] is True
    assert result.details["classifier"]["calibrated"] is True
    assert result.details["classifier"]["temperature"] == 0.7584
    assert set(np.unique(result.labels)) == {0, 1, 2}
    assert result.details["_steps"] == ["segmenting", "classifying", "measuring"]
    processing = result.details["processing"]  # D221
    assert processing["device"] == "cpu"
    assert [s["step"] for s in processing["steps"]] == ["outline", "tumor_type", "location"]
    assert fakes.segment_calls == [("C", "cpu")] and fakes.classify_calls == 1


def test_no_tumor_does_not_run_the_classifier(monkeypatch: pytest.MonkeyPatch) -> None:
    speck = np.zeros(SHAPE, dtype=np.uint8)
    speck[20:22, 20:22, 20:22] = 1  # 8 voxels: removed, nothing left
    fakes = Fakes(monkeypatch, speck, top=0.9)
    result = run(speck)
    assert result.finding.label is TumorLabel.NO_TUMOR
    # the model was sure about the removed speck: the "no tumor" is not shown as certain
    assert result.finding.confidence == pytest.approx(0.1)
    assert not result.labels.any() and fakes.classify_calls == 0
    assert (
        result.details["classifier"] is None and result.details["cleaning"]["pieces_removed"] == 1
    )


def test_an_empty_segmentation_is_no_tumor_with_high_confidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    Fakes(monkeypatch, np.zeros(SHAPE, dtype=np.uint8), top=0.03)
    result = run(np.zeros(SHAPE, dtype=np.uint8))
    assert result.finding.label is TumorLabel.NO_TUMOR
    assert result.finding.confidence == pytest.approx(0.97)


@pytest.mark.parametrize("alignment", [lying(overlap=0.7), RuntimeError("no samples in 'x'")])
def test_a_scan_that_cannot_be_aligned_cannot_be_verified_and_says_why(
    monkeypatch: pytest.MonkeyPatch, alignment: Alignment | Exception
) -> None:
    labels = np.zeros((50, 50, 50), dtype=np.uint8)
    labels[10:20, 10:20, 10:20] = 1
    Fakes(monkeypatch, labels, alignment=alignment)
    result = run(labels)
    assert result.finding.hemisphere is Hemisphere.CANNOT_VERIFY and result.finding.regions == ()
    location = result.details["location"]
    assert (location["verified"], location["reason"]) == (False, "not_aligned")
    assert "placement" not in location and location["alignment"]
    assert result.finding.volume_ml == 1.0  # the size is still measured


def deep_left_frontal(shape: tuple[int, int, int] = SHAPE) -> npt.NDArray[np.uint8]:
    """Far enough from every border for the error of an alignment (6, 12, 12 mm)."""
    labels = np.zeros(shape, dtype=np.uint8)
    labels[8:18, 42:46, 14:26] = 1
    return labels


def test_a_scan_on_another_grid_gets_its_side_through_the_alignment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    labels = deep_left_frontal((50, 70, 50))
    Fakes(monkeypatch, labels, alignment=lying())
    result = run(labels)
    assert result.finding.hemisphere is Hemisphere.LEFT
    assert result.finding.regions == (Region.FRONTAL_LOBE,)
    location = result.details["location"]
    assert location["verified"] is True and location["misplaced"] is False
    assert location["placement"]["error_mm"] == [6.0, 12.0, 12.0]


def test_a_misplaced_scan_on_the_atlas_grid_is_not_measured_where_its_file_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As MEN_00071: the header fits the atlas, the brain does not. The file's own position would
    give "left"; the aligned one is on the right."""
    labels = deep_left_frontal()
    moved = lying(as_stored=0.81, shift=(34, 0, 0))
    Fakes(monkeypatch, labels, alignment=moved)
    result = run(labels)
    assert result.finding.hemisphere is Hemisphere.RIGHT
    assert result.details["location"]["misplaced"] is True
    json.dumps(result.details, allow_nan=False)  # it is stored as JSON


def test_a_side_that_depends_on_the_exact_position_is_not_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    labels = np.zeros(SHAPE, dtype=np.uint8)
    labels[24:29, 46:54, 14:26] = 1  # 1 mm left of the midline
    Fakes(monkeypatch, labels, alignment=lying(as_stored=0.8))
    result = run(labels)
    assert result.finding.hemisphere is Hemisphere.CANNOT_VERIFY and result.finding.regions == ()
    assert result.details["location"]["reason"] == "position_not_exact"


def test_a_raw_scan_is_masked_before_anything_sees_it(monkeypatch: pytest.MonkeyPatch) -> None:
    labels = left_frontal()
    Fakes(monkeypatch, labels)
    seen: dict[str, npt.NDArray[np.float32]] = {}
    inner = predict.segment

    def segment(model: Any, t1c: Any, t2: Any, *rest: Any) -> Any:
        seen["t1c"], seen["t2"] = t1c, t2
        return inner(model, t1c, t2, *rest)

    brain = np.zeros(SHAPE, dtype=bool)
    brain[10:50, 30:58, 10:30] = True
    monkeypatch.setattr(predict, "segment", segment)
    monkeypatch.setattr(predict, "is_raw", lambda t1c, ml: True)
    monkeypatch.setattr(predict, "find_brain", lambda *args: brain)
    monkeypatch.setattr(predict, "BRAIN_MARGIN_MM", 3.0)
    models = predict.Models(_Files(), _Files(), _Files())  # type: ignore[arg-type]
    image = np.ones(SHAPE, dtype=np.float32)
    options = predict.Options("cpu")
    result = predict.analyze_study(models, image, image, EYE, True, options=options, atlas=ATLAS)
    for volume in seen.values():
        assert volume[7, 40, 20] == 1 and volume[6, 40, 20] == 0  # 3 mm round the brain
    assert image.all()  # the scan itself is not changed
    assert result.details["brain_mask"]["used"] is True
    assert result.details["processing"]["steps"][0]["step"] == "brain_mask"


class _Scores(torch.nn.Module):
    """A gatekeeper that gives the slices these probabilities, one after the other."""

    def __init__(self, *scores: float) -> None:
        super().__init__()
        self.scores = list(scores)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return torch.logit(torch.tensor([[self.scores.pop(0)]], dtype=torch.float64))


@pytest.mark.parametrize(
    ("scores", "accepted"),
    [((0.9, 0.9, 0.51, 0.1, 0.1), True), ((0.99, 0.99, 0.49, 0.49, 0.1), False)],
)
def test_a_study_goes_on_when_three_of_five_slices_look_like_a_brain(  # D249
    monkeypatch: pytest.MonkeyPatch, scores: tuple[float, ...], accepted: bool
) -> None:
    fakes = Fakes(monkeypatch, left_frontal())
    models = predict.Models(_Files(), _Files(), None, Gate(_Scores(*scores), ()))  # type: ignore[arg-type]
    image = _volume(SHAPE)
    steps: list[str] = []
    result = predict.analyze_study(
        models, image, image, EYE, True, steps.append, predict.Options("cpu"), ATLAS
    )
    gate = result.details["gate"]
    assert gate["accepted"] is accepted and gate["threshold"] == THRESHOLD_3D == 0.5
    assert gate["scores"] == pytest.approx(scores)
    assert (gate["probability"] >= gate["threshold"]) is accepted  # what the API gives
    assert result.details["processing"]["steps"][0]["step"] == "brain_check"
    if accepted:
        assert result.finding.label is TumorLabel.GLIOMA and result.details["image_check"] is None
    else:  # no other model ran, and nothing is said about the scan
        assert result.finding == Finding(is_brain_mri=False)
        assert not fakes.segment_calls and not fakes.classify_calls and steps == []
        assert result.labels.shape == SHAPE and not result.labels.any()


def test_the_gate_sees_the_middle_slices_as_a_dicom_slice_is_seen() -> None:
    volume = np.zeros((8, 10, 40), dtype=np.float32)
    volume[:, :, 10:31] = np.random.default_rng(0).normal(100, 20, (8, 10, 21))  # 10 to 30
    pictures = middle_slices(volume)
    assert len(pictures) == 5
    for z, picture in zip((18, 19, 20, 21, 22), pictures, strict=True):
        one = AnalysisInput(InputType.IMAGE_2D, volume[:, :, z : z + 1], None)
        np.testing.assert_array_equal(picture, model_slice(one, from_volume=True))


def test_an_empty_volume_is_no_brain() -> None:
    accepted, numbers = check_brain(Gate(_Scores(), ()), np.zeros((4, 4, 4), dtype=np.float32))
    assert not accepted and numbers["scores"] == [] and numbers["probability"] == 0


def test_without_the_gatekeepers_file_the_3d_models_do_not_start(tmp_path: Path) -> None:
    for folder, reason in ((None, "not_configured"), (tmp_path, "file_missing")):
        with pytest.raises(ModelUnavailableError) as raised:
            load_gate_3d(folder)
        assert raised.value.reason.value == reason


def test_a_raw_scan_without_the_brain_mask_model_gets_no_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fakes = Fakes(monkeypatch, left_frontal())
    monkeypatch.setattr(predict, "is_raw", lambda t1c, ml: True)
    with pytest.raises(ModelUnavailableError, match="hd-bet"):
        run(left_frontal())
    assert not fakes.segment_calls


def test_a_file_without_orientation_cannot_be_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    Fakes(monkeypatch, left_frontal())
    result = run(left_frontal(), orientation_known=False)
    assert result.finding.hemisphere is Hemisphere.CANNOT_VERIFY
    assert result.details["location"]["reason"] == "orientation_missing"


def test_a_gpu_uses_setting_a(monkeypatch: pytest.MonkeyPatch) -> None:
    fakes = Fakes(monkeypatch, left_frontal())
    result = run(left_frontal(), device="cuda")
    assert fakes.segment_calls == [("A", "cuda")]
    assert result.details["segmentation"]["mirroring_axes"] == [0, 1, 2]
    assert result.details["segmentation"]["note"] is None


def test_gpu_out_of_memory_runs_once_on_the_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    fakes = Fakes(monkeypatch, left_frontal(), fail_first_on_gpu=True)
    result = run(left_frontal(), device="cuda")
    assert fakes.segment_calls == [("A", "cuda"), ("C", "cpu")]
    seg = result.details["segmentation"]
    assert (seg["setting"], seg["device"], seg["note"]) == ("C", "cpu", "gpu_out_of_memory")


def test_another_cpu_error_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: Any) -> Any:
        raise RuntimeError("out of memory")

    monkeypatch.setattr(predict, "segment", broken)
    with pytest.raises(RuntimeError):
        run(left_frontal())


@pytest.mark.parametrize(
    ("mirroring", "device", "setting"),
    [("auto", "cpu", "C"), ("auto", "cuda", "A"), ("on", "cpu", "B"), ("on", "cuda", "A"),
     ("off", "cpu", "C"), ("off", "cuda", "C")],
)  # fmt: skip
def test_the_mirroring_setting(mirroring: str, device: str, setting: str) -> None:  # D241
    assert predict.Options(device, mirroring).setting(torch.device(device)).key == setting


def test_the_device_setting(monkeypatch: pytest.MonkeyPatch) -> None:  # D241
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    assert [predict.choose_device(w).type for w in ("auto", "cpu", "cuda")] == [
        "cuda", "cpu", "cuda"
    ]  # fmt: skip
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    assert predict.choose_device("auto").type == "cpu"
    with pytest.raises(ModelUnavailableError) as caught:  # never the CPU in silence
        predict.choose_device("cuda")
    assert caught.value.reason is UnavailableReason.DEVICE_UNAVAILABLE


@pytest.mark.parametrize("fails", [False, True])
def test_the_models_leave_the_gpu_after_every_study(
    monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    left: list[str] = []
    Fakes(monkeypatch, left_frontal())
    monkeypatch.setattr(predict, "leave_gpu", lambda models: left.append("gpu"))
    if fails:

        def broken(*args: Any) -> Any:
            raise ValueError("broken")

        monkeypatch.setattr(predict, "segment", broken)
        with pytest.raises(ValueError, match="broken"):
            run(left_frontal(), device="cuda")
    else:
        run(left_frontal(), device="cuda")
    assert left == ["gpu"]


def test_the_whole_tumor_channel_is_found() -> None:
    class Labels:
        foreground_regions = ((1, 2), 1)

    class Plans:
        def get_label_manager(self, dataset: Any) -> Labels:
            return Labels()

    class Seg:
        plans_manager = Plans()
        dataset_json = None

    assert predict.whole_tumor_channel(Seg()) == 0  # type: ignore[arg-type]


# ------------------------------------------------------------------ near the sella (D242)


def test_the_closer_look_at_the_sella_is_stored_with_the_placement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    labels = deep_left_frontal((50, 70, 50))
    Fakes(monkeypatch, labels, alignment=lying())
    rows = np.eye(4)[:3]
    fit = sella.SellaFit(rows, 5, 0.5, (1.0, 1.0, 1.0), 1.0, (1.0, 0.0, 0.0, -29.5), 0.1, 0.9)
    monkeypatch.setattr(sella, "locate", lambda *args, **kwargs: fit)
    location = run(labels).details["location"]
    assert location["sella"]["used"] is True
    assert location["placement"]["sella"]["error_mm"] == list(sella.SELLA_ERROR_MM)
    json.dumps(location, allow_nan=False)


@pytest.mark.parametrize("kind", [RuntimeError, MemoryError])
def test_a_failure_near_the_sella_never_costs_the_result(
    monkeypatch: pytest.MonkeyPatch, kind: type[Exception]
) -> None:
    labels = deep_left_frontal((50, 70, 50))
    Fakes(monkeypatch, labels, alignment=lying())

    def fail(*args: Any, **kwargs: Any) -> None:
        raise kind("Failed to allocate memory for image.")

    monkeypatch.setattr(sella, "locate", fail)
    result = run(labels)
    assert result.finding.hemisphere is Hemisphere.LEFT  # as the brain's alignment says
    location = result.details["location"]
    assert location["sella"]["used"] is False and "memory" in location["sella"]["error"]
    assert "sella" not in location["placement"]


def test_a_scan_that_lies_on_the_atlas_is_measured_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every scan like the BraTS gliomas and meningiomas the rules were tuned on."""

    def never(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("not for a scan that keeps its own position")

    labels = deep_left_frontal()
    Fakes(monkeypatch, labels, alignment=lying(as_stored=0.95))
    monkeypatch.setattr(sella, "locate", never)
    result = run(labels)
    assert result.finding.hemisphere is Hemisphere.LEFT
    assert "placement" not in result.details["location"]


@pytest.mark.parametrize(("total_mb", "moved"), [(4096, 1), (12288, 1), (15360, 0), (24576, 0)])
def test_a_16_gb_card_keeps_the_networks(  # D257
    monkeypatch: pytest.MonkeyPatch, total_mb: int, moved: int
) -> None:
    left: list[str] = []
    emptied: list[str] = []
    card = SimpleNamespace(total_memory=total_mb * 1024 * 1024)
    monkeypatch.setattr(torch.cuda, "get_device_properties", lambda device: card)
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: emptied.append("cache"))
    monkeypatch.setattr(predict, "leave_gpu", lambda models: left.append("gpu"))
    predict.clear_gpu(cast(Any, None), torch.device("cuda"))
    assert (len(left), len(emptied)) == (moved, 1 - moved)
