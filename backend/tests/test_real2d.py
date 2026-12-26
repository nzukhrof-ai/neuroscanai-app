"""The real 2D models' code path without the real weights (CI cannot hold them, D158).

- The maths (mirror averaging, mean over models, temperature, the threshold, label order) with
  small fake networks whose logits are known.
- Preprocessing against the training scripts' own steps, written out here as they are there.
- Outline, crop, cross-check and skull check: tests/test_real2d_parts.py.
- Loading with the real architectures (timm, and the U-Net) and random weights saved to a temporary
  folder: the checksum check, `weights_only` loading, strict keys, the results files, and every
  refusal.
The same files with the real weights are checked by tests/test_real2d_local.py (skipped in CI).
"""

import dataclasses
import hashlib
import json
import math
import uuid
from pathlib import Path

import numpy as np
import pytest
import segmentation_models_pytorch as smp
import timm
import torch
import torchvision.transforms as T  # noqa: N812
from PIL import Image

from app.inference.analyzer import AnalysisInput
from app.inference.contract import (
    Finding,
    Hemisphere,
    InvalidFindingError,
    TumorLabel,
    build_facts_card,
)
from app.inference.real2d import manifest
from app.inference.real2d.loading import (
    Expected,
    LoadedModels,
    ModelPaths,
    ModelSpecs,
    ModelUnavailableError,
    UnavailableReason,
    load_models,
)
from app.inference.real2d.manifest import CLASS_ORDER, ModelFile, ModelSpec
from app.inference.real2d.predict import analyze_picture, ensemble_probabilities, gate_probability
from app.inference.real2d.preprocess import classifier_input, gate_input
from app.inference.real2d.slices import model_slice, to_u8
from app.models import InputType

# ---------------------------------------------------------------- the manifest


def test_the_manifest_names_the_trained_models() -> None:
    assert manifest.ANALYZER_NAME == "gate2-cls4-seg2d-crop-v1"
    assert manifest.GATE.architecture == "resnet18.a1_in1k"
    assert manifest.GATE.num_classes == 1
    assert manifest.CLASSIFIER.architecture == "convnext_tiny.fb_in22k_ft_in1k"
    assert manifest.CLASSIFIER.num_classes == 4
    assert [f.relative for f in manifest.CLASSIFIER.weights] == [
        f"fold{k}/model.pt" for k in range(5)
    ]
    assert CLASS_ORDER == (
        TumorLabel.GLIOMA,
        TumorLabel.MENINGIOMA,
        TumorLabel.PITUITARY,
        TumorLabel.NO_TUMOR,
    )
    assert manifest.SEGMENTER.architecture == "resnet34"
    assert (manifest.SEGMENTER.num_classes, manifest.SEGMENTER.results) == (1, None)
    assert manifest.CROP_CLASSIFIER.architecture == "convnext_tiny.fb_in22k_ft_in1k"
    assert CLASS_ORDER[:3] == manifest.CROP_CLASS_ORDER
    assert manifest.EXPECTED_CROP_TEMPERATURE == 0.8287
    checksums = [
        f.sha256
        for spec in (
            manifest.GATE,
            manifest.CLASSIFIER,
            manifest.SEGMENTER,
            manifest.CROP_CLASSIFIER,
        )
        for f in (*spec.weights, *([spec.results] if spec.results else []))
    ]
    assert len(checksums) == len(set(checksums)) == 15
    assert all(len(c) == 64 and int(c, 16) >= 0 for c in checksums)


# ---------------------------------------------------------------- the 8-bit picture


def _training_to_u8(a: np.ndarray) -> np.ndarray:
    """to_u8 exactly as in ml/training/prep2d_kaggle.py and cls4_colab.py."""
    lo, hi = np.percentile(a, [0.5, 99.5])
    out: np.ndarray = (np.clip((a - lo) / max(hi - lo, 1e-6), 0, 1) * 255).astype(np.uint8)
    return out


def test_to_u8_matches_the_training_scripts() -> None:
    values = np.random.default_rng(3).normal(800, 300, (64, 48)).astype(np.float32)
    values[0, 0] = 1e6  # an outlier the percentiles clip away
    assert np.array_equal(to_u8(values), _training_to_u8(values))
    flat = np.full((8, 8), 7.0, dtype=np.float32)  # no contrast: all zero, no division by zero
    assert not to_u8(flat).any()


def test_a_png_picture_is_its_clean_pixels() -> None:
    pixels = np.arange(12, dtype=np.float32).reshape(3, 4, 1)
    picture = model_slice(AnalysisInput(InputType.IMAGE_2D, pixels, None), from_volume=False)
    assert picture.dtype == np.uint8
    assert np.array_equal(picture, np.arange(12).reshape(3, 4))


@pytest.mark.parametrize("thin_axis", [0, 1, 2])
def test_a_dicom_slice_is_turned_and_scaled_like_ixi(thin_axis: int) -> None:
    shape = [20, 30, 40]
    shape[thin_axis] = 1
    voxels = np.random.default_rng(thin_axis).uniform(0, 3000, shape).astype(np.float32)
    picture = model_slice(AnalysisInput(InputType.IMAGE_2D, voxels, 1.0), from_volume=True)
    expected = _training_to_u8(np.rot90(np.take(voxels, 0, axis=thin_axis)))
    assert np.array_equal(picture, expected)


def test_model_slice_refuses_what_is_not_one_2d_image() -> None:
    with pytest.raises(ValueError, match="2D images only"):
        model_slice(
            AnalysisInput(InputType.VOLUME_3D, np.zeros((4, 4, 4), np.float32), 1.0),
            from_volume=True,
        )
    with pytest.raises(ValueError, match="one voxel thick"):
        model_slice(
            AnalysisInput(InputType.IMAGE_2D, np.zeros((1, 1, 4), np.float32), 1.0),
            from_volume=True,
        )


# ---------------------------------------------------------------- the input tensors


def _picture(rows: int = 97, columns: int = 131, seed: int = 0) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 256, (rows, columns), dtype=np.uint8)


def test_the_gate_input_follows_gate_kaggle() -> None:
    picture = _picture()
    # gate_kaggle.py: norm_img, then tf_ev
    grey = Image.fromarray(picture).convert("L")
    small = np.asarray(grey.resize((128, 128), Image.Resampling.BILINEAR))
    tf_ev = T.Compose(
        [T.ToPILImage(), T.Grayscale(3), T.ToTensor(), T.Normalize([0.5] * 3, [0.25] * 3)]
    )
    expected = tf_ev(small).unsqueeze(0)
    actual = gate_input(picture)
    assert actual.shape == (1, 3, 128, 128)
    assert actual.dtype == torch.float32
    assert torch.equal(actual, expected)


def test_the_classifier_input_follows_cls4_colab() -> None:
    picture = _picture()
    norm = T.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])
    t_eval = T.Compose([T.Resize((256, 256)), T.ToTensor(), norm])  # cls4_colab.py
    expected = t_eval(Image.fromarray(picture).convert("RGB")).unsqueeze(0)
    actual = classifier_input(picture)
    assert actual.shape == (1, 3, 256, 256)
    assert torch.equal(actual, expected)
    unnormalised = (
        actual[0] * torch.tensor([0.229, 0.224, 0.225])[:, None, None]
        + torch.tensor([0.485, 0.456, 0.406])[:, None, None]
    )
    assert torch.allclose(unnormalised[0], unnormalised[1], atol=1e-6)
    assert torch.allclose(unnormalised[1], unnormalised[2], atol=1e-6)


@pytest.mark.parametrize("bad", [np.zeros((4, 4, 3), np.uint8), np.zeros((4, 4), np.float32)])
def test_preprocessing_refuses_anything_but_a_2d_uint8_picture(bad: np.ndarray) -> None:
    with pytest.raises(ValueError, match="2D uint8"):
        gate_input(bad)
    with pytest.raises(ValueError, match="2D uint8"):
        classifier_input(bad)


# ---------------------------------------------------------------- the maths, with fake networks


class _Fixed(torch.nn.Module):
    """Returns the same logits for every input."""

    def __init__(self, logits: list[float]) -> None:
        super().__init__()
        self.logits = torch.tensor([logits])

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.logits.expand(x.shape[0], -1)


class _LeftRight(torch.nn.Module):
    """Gives `left` when the left half is brighter, `right` otherwise: shows the mirror image
    was averaged in, and mirrored along the width."""

    def __init__(self, left: list[float], right: list[float]) -> None:
        super().__init__()
        self.left, self.right = torch.tensor([left]), torch.tensor([right])

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        width = x.shape[3]
        brighter_left = x[..., : width // 2].mean() > x[..., width // 2 :].mean()
        return self.left if brighter_left else self.right


def _softmax(z: np.ndarray) -> np.ndarray:
    e = np.exp(z - z.max())
    out: np.ndarray = e / e.sum()
    return out


def test_the_mirror_image_is_averaged_along_the_width() -> None:
    x = torch.zeros(1, 3, 8, 8)
    x[..., :4] = 1.0  # bright left half; its top/bottom mirror would not change that
    model = _LeftRight([4.0, 0.0, 0.0, 0.0], [0.0, 2.0, 0.0, 0.0])
    got = ensemble_probabilities((model,), x, temperature=1.0)
    expected = _softmax(np.array([2.0, 1.0, 0.0, 0.0]))  # (left + right) / 2
    assert np.allclose(got, expected, atol=1e-6)


def test_logits_are_averaged_over_models_then_divided_by_the_temperature() -> None:
    a, b = [2.0, 0.0, -1.0, 0.5], [0.0, 1.0, 1.0, -0.5]
    x = torch.zeros(1, 3, 8, 8)
    got = ensemble_probabilities((_Fixed(a), _Fixed(b)), x, temperature=0.611)
    mean = (np.array(a) + np.array(b)) / 2
    assert np.allclose(got, _softmax(mean / 0.611), atol=1e-6)
    # not the mean of the models' probabilities
    assert not np.allclose(got, (_softmax(np.array(a) / 0.611) + _softmax(np.array(b) / 0.611)) / 2)
    assert math.isclose(sum(got), 1.0, abs_tol=1e-6)


def test_a_temperature_below_one_sharpens() -> None:
    x = torch.zeros(1, 3, 8, 8)
    logits = [1.0, 0.5, 0.0, 0.0]
    sharp = ensemble_probabilities((_Fixed(logits),), x, temperature=0.611)
    plain = ensemble_probabilities((_Fixed(logits),), x, temperature=1.0)
    assert max(sharp) > max(plain)


def test_ensemble_refuses_wrong_shapes_and_settings() -> None:
    x = torch.zeros(1, 3, 8, 8)
    with pytest.raises(ValueError, match="one logit per class"):
        ensemble_probabilities((_Fixed([1.0, 2.0]),), x, temperature=1.0)
    with pytest.raises(ValueError, match="positive temperature"):
        ensemble_probabilities((_Fixed([0.0] * 4),), x, temperature=0.0)
    with pytest.raises(ValueError, match="at least one model"):
        ensemble_probabilities((), x, temperature=1.0)
    with pytest.raises(ValueError, match="one logit"):
        gate_probability(_Fixed([1.0, 2.0]), x)


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


class _Refuses(torch.nn.Module):
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        raise AssertionError("this model must not run on this picture")


class _Square(torch.nn.Module):
    """A segmenter that outlines the middle: `side` x `side` of the 256 x 256 pixels."""

    def __init__(self, side: int) -> None:
        super().__init__()
        self.side = side

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = torch.full((1, 1, 256, 256), -9.0)
        low = 128 - self.side // 2
        out[..., low : low + self.side, low : low + self.side] = 9.0
        return out


TUMOR, NO_TUMOR = [3.0, 0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 4.0]


def _models(
    gate_p: float = 0.9999,
    logits: list[float] = TUMOR,
    threshold: float = 0.9975,
    *,
    outlined: int = 64,
    crop: torch.nn.Module | None = None,
) -> LoadedModels:
    return LoadedModels(
        gate=_Fixed([_logit(gate_p)]),
        gate_threshold=threshold,
        classifiers=(_Fixed(logits),),
        temperature=0.611,
        segmenter=_Square(outlined),
        crop_classifiers=(crop or _Fixed([0.0, 3.0, 0.0]),),
        crop_temperature=0.8287,
        files=(),
    )


def test_the_gatekeeper_accepts_at_the_threshold_and_refuses_below() -> None:
    # float32 sigmoid of the logit gives back p to about 1e-7; compare with what the gate gives
    p = gate_probability(_Fixed([_logit(0.9975)]), torch.zeros(1, 3, 8, 8))
    at = analyze_picture(_models(0.9975, threshold=p), _picture())
    assert at.finding is not None and at.finding.is_brain_mri is True
    refuses = _Refuses()
    below = LoadedModels(
        gate=_Fixed([_logit(0.9975)]),
        gate_threshold=math.nextafter(p, 1.0),
        classifiers=(refuses,),
        temperature=0.611,
        segmenter=refuses,
        crop_classifiers=(refuses,),
        crop_temperature=0.8287,
        files=(),
    )
    refused = analyze_picture(below, _picture())
    assert refused.finding == Finding(is_brain_mri=False)
    assert refused.mask is None and refused.refusal is None
    assert refused.details["classifier"] is None and refused.details["presence"] is None
    assert refused.details["gate"] == {"probability": p, "threshold": math.nextafter(p, 1.0)}


@pytest.mark.parametrize("index", range(3))
def test_the_type_comes_from_the_crop_model_not_from_cls4(index: int) -> None:
    logits = [0.0] * 3
    logits[index] = 2.0
    other = [5.0 if i == (index + 1) % 3 else 0.0 for i in range(4)]  # cls4 says another type
    result = analyze_picture(_models(logits=other, crop=_Fixed(logits)), _picture())
    expected = _softmax(np.array(logits) / 0.8287)
    assert result.finding is not None
    assert result.finding.label is CLASS_ORDER[index]
    assert result.finding.confidence == pytest.approx(expected[index], abs=1e-6)
    assert result.finding.always_uncertain is False
    assert result.finding.hemisphere is None and result.finding.regions == ()
    probabilities = result.details["classifier"]["probabilities"]
    assert list(probabilities) == ["glioma", "meningioma", "pituitary"]
    assert probabilities[CLASS_ORDER[index].value] == result.finding.confidence
    # The outline: on the picture's own grid; its area in percent of the image.
    assert result.mask is not None and result.mask.shape == (97, 131)
    assert set(np.unique(result.mask)) == {0, 1}
    assert result.details["outline"]["area_percent"] == pytest.approx(100 * 64**2 / 256**2)
    assert result.details["presence"]["result"] == "both_tumor"


def test_a_suspected_tumor_without_an_outline_has_no_type() -> None:
    result = analyze_picture(_models(outlined=0, crop=_Refuses()), _picture())
    assert result.finding == Finding(
        is_brain_mri=True, label=TumorLabel.CANNOT_DETERMINE, always_uncertain=True
    )
    assert result.finding.confidence is None and result.mask is None
    assert result.details["presence"]["result"] == "not_outlined"
    assert result.details["classifier"] is None


def test_an_outline_against_cls4s_no_tumor_is_a_type_but_always_uncertain() -> None:
    result = analyze_picture(_models(logits=NO_TUMOR, crop=_Fixed([0.0, 0.0, 9.0])), _picture())
    assert result.finding is not None and result.finding.label is TumorLabel.PITUITARY
    assert result.finding.confidence is not None and result.finding.confidence > 0.99
    assert result.finding.always_uncertain is True
    assert result.mask is not None
    assert result.details["presence"]["result"] == "checks_disagree"
    card = build_facts_card(
        InputType.IMAGE_2D,
        result.finding,
        mask_id=uuid.uuid4(),
        uncertain_threshold=0.70,
        orientation_missing=False,
    )
    assert card.tumor_type is not None and card.tumor_type.uncertain is True


@pytest.mark.parametrize("outlined", [0, 8])  # 8 x 8 pixels: 0.098%, below the minimum
def test_no_tumor_needs_both_checks_and_keeps_cls4s_confidence(outlined: int) -> None:
    models = _models(logits=NO_TUMOR, outlined=outlined, crop=_Refuses())
    result = analyze_picture(models, _picture())
    assert result.finding is not None and result.finding.label is TumorLabel.NO_TUMOR
    assert result.finding.confidence == pytest.approx(
        _softmax(np.array(NO_TUMOR) / 0.611)[3], abs=1e-6
    )
    assert result.mask is None
    assert result.details["presence"]["result"] == "both_no_tumor"


# ---------------------------------------------------------------- the facts card for 2D


@pytest.mark.parametrize(
    ("confidence", "uncertain"), [(0.6999, True), (0.70, False), (0.95, False)]
)
def test_a_real_2d_tumor_card(confidence: float, uncertain: bool) -> None:
    finding = Finding(is_brain_mri=True, label=TumorLabel.MENINGIOMA, confidence=confidence)
    card = build_facts_card(
        InputType.IMAGE_2D,
        finding,
        mask_id=None,
        uncertain_threshold=0.70,
        orientation_missing=False,
    )
    assert card.model_dump(mode="json") == {
        "input_type": "2d_image",
        "is_brain_mri": True,
        "tumor_present": True,
        "tumor_type": {"label": "meningioma", "confidence": confidence, "uncertain": uncertain},
        "hemisphere": "cannot_verify",
        "regions": [],
        "volume_ml": None,
        "mask_file": None,  # results from before 2D outlines (D155)
    }


def test_a_3d_tumor_still_needs_a_mask() -> None:
    finding = Finding(
        is_brain_mri=True,
        label=TumorLabel.GLIOMA,
        confidence=0.9,
        hemisphere=Hemisphere.LEFT,
        volume_ml=3.0,
    )
    with pytest.raises(InvalidFindingError):
        build_facts_card(
            InputType.VOLUME_3D,
            finding,
            mask_id=None,
            uncertain_threshold=0.7,
            orientation_missing=False,
        )


# ---------------------------------------------------------------- loading, real architectures


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


TEST_EXPECTED = Expected(gate_threshold=0.9, temperature=0.8, crop_temperature=0.7, tolerance=0.01)
TEST_FILES = [
    "gate2_resnet18.zip",
    "gate_results.json",
    "fold0/model.pt",
    "fold1/model.pt",
    "results.json",
    "model_seg2d.pt",
    "fold0/model.pt",
    "calibration.json",
]
Models = tuple[ModelPaths, ModelSpecs]


def _write_models(root: Path) -> Models:
    """resnet18 (1 logit), two convnext_tiny folds (4 classes), the U-Net and one convnext_tiny
    fold (3 types), random weights, saved as the training scripts save them."""
    torch.manual_seed(0)
    gate_dir, cls_dir, crop_dir = root / "gate2", root / "cls4", root / "crop"
    segmenter_file = root / "model_seg2d.pt"
    gate_dir.mkdir()
    gate = timm.create_model(manifest.GATE.architecture, pretrained=False, num_classes=1)
    torch.save(gate.state_dict(), gate_dir / "gate2_resnet18.zip")
    (gate_dir / "gate_results.json").write_text(json.dumps({"threshold": 0.9}))
    for folder, folds, spec in (
        (cls_dir, 2, manifest.CLASSIFIER),
        (crop_dir, 1, manifest.CROP_CLASSIFIER),
    ):
        for k in range(folds):
            (folder / f"fold{k}").mkdir(parents=True)
            model = timm.create_model(
                spec.architecture, pretrained=False, num_classes=spec.num_classes
            )
            torch.save(model.state_dict(), folder / f"fold{k}" / "model.pt")
    (cls_dir / "results.json").write_text(json.dumps({"T": 0.8}))
    (crop_dir / "calibration.json").write_text(json.dumps({"temperature": 0.7}))
    unet = smp.Unet(manifest.SEGMENTER.architecture, encoder_weights=None, classes=1)
    torch.save(unet.state_dict(), segmenter_file)

    def files(base: ModelSpec, folder: Path, weights: list[str], results: str | None) -> ModelSpec:
        return dataclasses.replace(
            base,
            version="test",
            weights=tuple(ModelFile(w, _sha(folder / w)) for w in weights),
            results=ModelFile(results, _sha(folder / results)) if results else None,
        )

    folds2 = ["fold0/model.pt", "fold1/model.pt"]
    return (
        ModelPaths(gate_dir, cls_dir, segmenter_file, crop_dir),
        ModelSpecs(
            gate=files(manifest.GATE, gate_dir, ["gate2_resnet18.zip"], "gate_results.json"),
            classifier=files(manifest.CLASSIFIER, cls_dir, folds2, "results.json"),
            segmenter=files(manifest.SEGMENTER, root, ["model_seg2d.pt"], None),
            crop=files(manifest.CROP_CLASSIFIER, crop_dir, folds2[:1], "calibration.json"),
        ),
    )


@pytest.fixture(scope="module")
def random_models(tmp_path_factory: pytest.TempPathFactory) -> Models:
    return _write_models(tmp_path_factory.mktemp("models"))


def test_random_weight_models_load_and_run_the_whole_path(random_models: Models) -> None:
    paths, specs = random_models
    loaded = load_models(paths, specs=specs, expected=TEST_EXPECTED)
    assert (loaded.gate_threshold, loaded.temperature, loaded.crop_temperature) == (0.9, 0.8, 0.7)
    assert (len(loaded.classifiers), len(loaded.crop_classifiers)) == (2, 1)
    networks = (loaded.gate, loaded.segmenter, *loaded.classifiers, *loaded.crop_classifiers)
    assert not any(m.training for m in networks)
    assert [r.file for r in loaded.files] == TEST_FILES
    # Accept everything, so the other models run too.
    accepting = dataclasses.replace(loaded, gate_threshold=0.0)
    picture = _picture(200, 160)
    first = analyze_picture(accepting, picture)
    second = analyze_picture(accepting, picture)
    # The processing record (D221): the steps in order; their times are all that may differ.
    for result in (first, second):
        assert result.details["processing"]["device"] == "cpu"
        steps = [s["step"] for s in result.details["processing"].pop("steps")]
        assert steps[:3] == ["mri_check", "tumor_check", "outline"]
    assert (first.finding, first.details) == (second.finding, second.details)  # deterministic
    assert first.finding is not None and first.finding.is_brain_mri is True
    probabilities = first.details["presence"]["probabilities"]
    assert math.isclose(sum(probabilities.values()), 1.0, abs_tol=1e-5)
    assert json.loads(json.dumps(first.details)) == first.details  # stored as JSON


def _refusal(
    models: Models,
    paths: dict[str, Path | None] | None = None,
    specs: dict[str, ModelSpec] | None = None,
) -> UnavailableReason:
    with pytest.raises(ModelUnavailableError) as caught:
        load_models(
            dataclasses.replace(models[0], **(paths or {})),
            specs=dataclasses.replace(models[1], **(specs or {})),
            expected=TEST_EXPECTED,
        )
    return caught.value.reason


PATHS = ["gate_dir", "classifier_dir", "segmenter_file", "crop_dir"]


@pytest.mark.parametrize("name", PATHS)
def test_an_empty_setting_is_not_configured(random_models: Models, name: str) -> None:
    assert _refusal(random_models, {name: None}) is UnavailableReason.NOT_CONFIGURED


@pytest.mark.parametrize("name", PATHS)
def test_a_missing_folder_or_file_is_refused(
    random_models: Models, tmp_path: Path, name: str
) -> None:
    assert _refusal(random_models, {name: tmp_path / "no"}) is UnavailableReason.FILE_MISSING


@pytest.mark.parametrize("name", ["gate", "segmenter", "crop"])
def test_a_changed_or_missing_weights_file_is_refused(random_models: Models, name: str) -> None:
    spec: ModelSpec = getattr(random_models[1], name)
    wrong = dataclasses.replace(spec, weights=(ModelFile(spec.weights[0].relative, "f" * 64),))
    assert _refusal(random_models, specs={name: wrong}) is UnavailableReason.CHECKSUM_MISMATCH


def test_one_missing_fold_is_refused(random_models: Models) -> None:
    spec = random_models[1].crop
    extra = (*spec.weights, ModelFile("fold9/model.pt", "0" * 64))
    wrong = dataclasses.replace(spec, weights=extra)
    assert _refusal(random_models, specs={"crop": wrong}) is UnavailableReason.FILE_MISSING


def _copy_with(models: Models, root: Path, name: str, content: bytes) -> tuple[Path, ModelSpec]:
    """The gate folder with one file replaced, and a spec whose checksums fit it."""
    gate_dir, gate_spec = models[0].gate_dir, models[1].gate
    assert gate_dir is not None and gate_spec.results is not None
    folder = root / "gate_copy"
    folder.mkdir()
    for path in gate_dir.iterdir():
        (folder / path.name).write_bytes(path.read_bytes())
    (folder / name).write_bytes(content)
    return folder, dataclasses.replace(
        gate_spec,
        weights=tuple(ModelFile(f.relative, _sha(folder / f.relative)) for f in gate_spec.weights),
        results=ModelFile(gate_spec.results.relative, _sha(folder / gate_spec.results.relative)),
    )


def test_a_file_that_is_not_the_architectures_weights_is_refused(
    random_models: Models, tmp_path: Path
) -> None:
    cls_dir = random_models[0].classifier_dir
    assert cls_dir is not None
    # The checksum fits, but the content is a convnext state_dict, not resnet18's.
    convnext = (cls_dir / "fold0" / "model.pt").read_bytes()
    folder, spec = _copy_with(random_models, tmp_path, "gate2_resnet18.zip", convnext)
    assert (
        _refusal(random_models, {"gate_dir": folder}, {"gate": spec})
        is UnavailableReason.LOAD_FAILED
    )


def test_a_file_with_code_in_it_is_refused_not_run(random_models: Models, tmp_path: Path) -> None:
    import io
    import pickle

    class Payload:
        def __reduce__(self) -> tuple[object, tuple[str]]:
            return (print, ("this must never run",))

    buffer = io.BytesIO()
    torch.save({"conv1.weight": Payload()}, buffer, pickle_module=pickle)
    folder, spec = _copy_with(random_models, tmp_path, "gate2_resnet18.zip", buffer.getvalue())
    assert (
        _refusal(random_models, {"gate_dir": folder}, {"gate": spec})
        is UnavailableReason.LOAD_FAILED
    )


@pytest.mark.parametrize(
    "content",
    [b"not json", b"{}", b'{"threshold": "0.9"}', b'{"threshold": 0.5}', b'{"threshold": NaN}'],
)
def test_a_results_file_that_says_something_else_is_refused(
    random_models: Models, tmp_path: Path, content: bytes
) -> None:
    folder, spec = _copy_with(random_models, tmp_path, "gate_results.json", content)
    reason = _refusal(random_models, {"gate_dir": folder}, {"gate": spec})
    assert reason is UnavailableReason.BAD_RESULTS_FILE
