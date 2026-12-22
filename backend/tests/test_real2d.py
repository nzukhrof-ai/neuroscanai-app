"""The real 2D models' code path without the real weights (CI cannot hold them, D158).

- The maths (mirror averaging, mean over models, temperature, the threshold, label order) with
  small fake networks whose logits are known.
- Preprocessing against the training scripts' own steps, written out here as they are there.
- Loading with the real timm architectures and random weights saved to a temporary folder: the
  checksum check, `weights_only` loading, strict keys, the results files, and every refusal.
The same files with the real weights are checked by tests/test_real2d_local.py (skipped in CI).
"""

import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pytest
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
    assert manifest.ANALYZER_NAME == "gate2-cls4-v1"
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
    checksums = [
        f.sha256
        for spec in (manifest.GATE, manifest.CLASSIFIER)
        for f in (*spec.weights, spec.results)
    ]
    assert len(checksums) == len(set(checksums)) == 8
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
        raise AssertionError("the classifier must not run on a scan the gatekeeper refused")


def _models(gate_p: float, logits: list[float], threshold: float = 0.9975) -> LoadedModels:
    return LoadedModels(
        gate=_Fixed([_logit(gate_p)]),
        gate_threshold=threshold,
        classifiers=(_Fixed(logits),),
        temperature=0.611,
        files=(),
    )


def test_the_gatekeeper_accepts_at_the_threshold_and_refuses_below() -> None:
    # float32 sigmoid of the logit gives back p to about 1e-7; compare with what the gate gives
    p = gate_probability(_Fixed([_logit(0.9975)]), torch.zeros(1, 3, 8, 8))
    at = analyze_picture(_models(0.9975, [3.0, 0, 0, 0], threshold=p), _picture())
    assert at.finding.is_brain_mri is True
    below = LoadedModels(
        gate=_Fixed([_logit(0.9975)]),
        gate_threshold=math.nextafter(p, 1.0),
        classifiers=(_Refuses(),),
        temperature=0.611,
        files=(),
    )
    refused = analyze_picture(below, _picture())
    assert refused.finding == Finding(is_brain_mri=False)
    assert refused.details["classifier"] is None
    assert refused.details["gate"] == {"probability": p, "threshold": math.nextafter(p, 1.0)}


@pytest.mark.parametrize("index", range(4))
def test_the_label_is_the_most_probable_class_in_training_order(index: int) -> None:
    logits = [0.0] * 4
    logits[index] = 2.0
    result = analyze_picture(_models(0.9999, logits), _picture())
    expected_p = _softmax(np.array(logits) / 0.611)
    assert result.finding.label is CLASS_ORDER[index]
    assert result.finding.confidence == pytest.approx(expected_p[index], abs=1e-6)
    assert result.finding.hemisphere is None and result.finding.regions == ()
    probabilities = result.details["classifier"]["probabilities"]
    assert list(probabilities) == ["glioma", "meningioma", "pituitary", "no_tumor"]
    assert probabilities[CLASS_ORDER[index].value] == result.finding.confidence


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
        "mask_file": None,  # no outline: 2D segmentation is not trained yet (D155)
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


TEST_EXPECTED = Expected(gate_threshold=0.9, temperature=0.8, tolerance=0.01)


def _write_models(root: Path) -> tuple[Path, Path, ModelSpec, ModelSpec]:
    """resnet18 (1 logit) and two convnext_tiny folds (4 classes), random weights, saved as the
    training scripts save them (torch.save(state_dict))."""
    torch.manual_seed(0)
    gate_dir, cls_dir = root / "gate2", root / "cls4"
    gate_dir.mkdir()
    gate = timm.create_model(manifest.GATE.architecture, pretrained=False, num_classes=1)
    torch.save(gate.state_dict(), gate_dir / "gate2_resnet18.zip")
    (gate_dir / "gate_results.json").write_text(json.dumps({"threshold": 0.9}))
    folds = []
    for k in range(2):
        (cls_dir / f"fold{k}").mkdir(parents=True)
        model = timm.create_model(manifest.CLASSIFIER.architecture, pretrained=False, num_classes=4)
        torch.save(model.state_dict(), cls_dir / f"fold{k}" / "model.pt")
        folds.append(f"fold{k}/model.pt")
    (cls_dir / "results.json").write_text(json.dumps({"T": 0.8}))

    def spec(base: ModelSpec, folder: Path, weights: list[str], results: str) -> ModelSpec:
        return ModelSpec(
            name=base.name,
            version="test",
            architecture=base.architecture,
            num_classes=base.num_classes,
            weights=tuple(ModelFile(w, _sha(folder / w)) for w in weights),
            results=ModelFile(results, _sha(folder / results)),
            evaluated_on="2026-01-01",
            evaluated_in="test",
        )

    return (
        gate_dir,
        cls_dir,
        spec(manifest.GATE, gate_dir, ["gate2_resnet18.zip"], "gate_results.json"),
        spec(manifest.CLASSIFIER, cls_dir, folds, "results.json"),
    )


@pytest.fixture(scope="module")
def random_models(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[Path, Path, ModelSpec, ModelSpec]:
    return _write_models(tmp_path_factory.mktemp("models"))


def _load(models: tuple[Path, Path, ModelSpec, ModelSpec]) -> LoadedModels:
    gate_dir, cls_dir, gate_spec, cls_spec = models
    return load_models(
        gate_dir, cls_dir, gate_spec=gate_spec, classifier_spec=cls_spec, expected=TEST_EXPECTED
    )


def test_random_weight_models_load_and_run_the_whole_path(
    random_models: tuple[Path, Path, ModelSpec, ModelSpec],
) -> None:
    loaded = _load(random_models)
    assert (loaded.gate_threshold, loaded.temperature) == (0.9, 0.8)
    assert len(loaded.classifiers) == 2
    assert not loaded.gate.training and not any(m.training for m in loaded.classifiers)
    assert [r.file for r in loaded.files] == [
        "gate2_resnet18.zip",
        "gate_results.json",
        "fold0/model.pt",
        "fold1/model.pt",
        "results.json",
    ]
    # Accept everything, so the classifier runs too.
    accepting = LoadedModels(loaded.gate, 0.0, loaded.classifiers, loaded.temperature, loaded.files)
    picture = _picture(200, 160)
    first = analyze_picture(accepting, picture)
    second = analyze_picture(accepting, picture)
    assert first == second  # deterministic
    assert first.finding.is_brain_mri is True
    probabilities = first.details["classifier"]["probabilities"]
    assert math.isclose(sum(probabilities.values()), 1.0, abs_tol=1e-5)
    assert first.finding.confidence == max(probabilities.values())
    assert json.loads(json.dumps(first.details)) == first.details  # stored as JSON


def _refusal(
    models: tuple[Path, Path, ModelSpec, ModelSpec], **changes: object
) -> UnavailableReason:
    gate_dir, cls_dir, gate_spec, cls_spec = models
    arguments: dict[str, object] = {
        "gate_dir": gate_dir,
        "classifier_dir": cls_dir,
        "gate_spec": gate_spec,
        "classifier_spec": cls_spec,
        "expected": TEST_EXPECTED,
    }
    arguments.update(changes)
    with pytest.raises(ModelUnavailableError) as caught:
        load_models(**arguments)  # type: ignore[arg-type]
    return caught.value.reason


def test_an_empty_setting_is_not_configured(
    random_models: tuple[Path, Path, ModelSpec, ModelSpec],
) -> None:
    assert _refusal(random_models, gate_dir=None) is UnavailableReason.NOT_CONFIGURED
    assert _refusal(random_models, classifier_dir=None) is UnavailableReason.NOT_CONFIGURED


def test_a_missing_folder_or_file_is_refused(
    random_models: tuple[Path, Path, ModelSpec, ModelSpec], tmp_path: Path
) -> None:
    assert _refusal(random_models, gate_dir=tmp_path / "nowhere") is UnavailableReason.FILE_MISSING
    cls_spec = random_models[3]
    extra = ModelSpec(
        **{
            **cls_spec.__dict__,
            "weights": (*cls_spec.weights, ModelFile("fold9/model.pt", "0" * 64)),
        }
    )
    assert _refusal(random_models, classifier_spec=extra) is UnavailableReason.FILE_MISSING


def test_a_changed_file_is_refused_by_its_checksum(
    random_models: tuple[Path, Path, ModelSpec, ModelSpec],
) -> None:
    _, _, gate_spec, _ = random_models
    (weights,) = gate_spec.weights
    wrong = ModelSpec(**{**gate_spec.__dict__, "weights": (ModelFile(weights.relative, "f" * 64),)})
    assert _refusal(random_models, gate_spec=wrong) is UnavailableReason.CHECKSUM_MISMATCH


def _copy_with(
    models: tuple[Path, Path, ModelSpec, ModelSpec], root: Path, name: str, content: bytes
) -> tuple[Path, ModelSpec]:
    """The gate folder with one file replaced, and a spec whose checksums fit it."""
    gate_dir, _, gate_spec, _ = models
    folder = root / "gate_copy"
    folder.mkdir()
    for path in gate_dir.iterdir():
        (folder / path.name).write_bytes(path.read_bytes())
    (folder / name).write_bytes(content)
    spec = ModelSpec(
        **{
            **gate_spec.__dict__,
            "weights": tuple(
                ModelFile(f.relative, _sha(folder / f.relative)) for f in gate_spec.weights
            ),
            "results": ModelFile(
                gate_spec.results.relative, _sha(folder / gate_spec.results.relative)
            ),
        }
    )
    return folder, spec


def test_a_file_that_is_not_the_architectures_weights_is_refused(
    random_models: tuple[Path, Path, ModelSpec, ModelSpec], tmp_path: Path
) -> None:
    _, cls_dir, _, _ = random_models
    # The checksum fits, but the content is a convnext state_dict, not resnet18's.
    convnext = (cls_dir / "fold0" / "model.pt").read_bytes()
    folder, spec = _copy_with(random_models, tmp_path, "gate2_resnet18.zip", convnext)
    assert _refusal(random_models, gate_dir=folder, gate_spec=spec) is UnavailableReason.LOAD_FAILED


def test_a_file_with_code_in_it_is_refused_not_run(
    random_models: tuple[Path, Path, ModelSpec, ModelSpec], tmp_path: Path
) -> None:
    import io
    import pickle

    class Payload:
        def __reduce__(self) -> tuple[object, tuple[str]]:
            return (print, ("this must never run",))

    buffer = io.BytesIO()
    torch.save({"conv1.weight": Payload()}, buffer, pickle_module=pickle)
    folder, spec = _copy_with(random_models, tmp_path, "gate2_resnet18.zip", buffer.getvalue())
    assert _refusal(random_models, gate_dir=folder, gate_spec=spec) is UnavailableReason.LOAD_FAILED


@pytest.mark.parametrize(
    "content",
    [b"not json", b"{}", b'{"threshold": "0.9"}', b'{"threshold": 0.5}', b'{"threshold": NaN}'],
)
def test_a_results_file_that_says_something_else_is_refused(
    random_models: tuple[Path, Path, ModelSpec, ModelSpec], tmp_path: Path, content: bytes
) -> None:
    folder, spec = _copy_with(random_models, tmp_path, "gate_results.json", content)
    reason = _refusal(random_models, gate_dir=folder, gate_spec=spec)
    assert reason is UnavailableReason.BAD_RESULTS_FILE
