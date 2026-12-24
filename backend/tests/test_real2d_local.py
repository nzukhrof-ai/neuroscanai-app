"""The real 2D model files on this machine (D158). Skipped unless RUN_REAL_MODELS=1 and
GATE2_MODEL_DIR, CLS4_MODEL_DIR, SEG2D_MODEL_PATH and CLS2D_CROP_MODEL_DIR point at the models;
CI has no model files.

Run locally (PowerShell, from backend/):
    $env:RUN_REAL_MODELS="1"; uv run pytest tests/test_real2d_local.py -v

Synthetic images only. Checks that the files are the ones in the manifest, that they load, the
shapes of what the models give, and that the same picture always gives the same answer.
"""

import dataclasses
import math
import os

import numpy as np
import pytest
import torch

from app.inference.contract import Finding
from app.inference.real2d import manifest
from app.inference.real2d.crop import crop_input, type_probabilities
from app.inference.real2d.loading import LoadedModels, ModelPaths, load_models
from app.inference.real2d.predict import analyze_picture, ensemble_probabilities, gate_probability
from app.inference.real2d.preprocess import classifier_input, gate_input
from app.inference.real2d.segment import segmenter_input, tumor_probability
from app.worker.inference_client import InferenceService


def _folders() -> ModelPaths | None:
    if os.environ.get("RUN_REAL_MODELS") != "1":
        return None
    from app.core.config import get_settings

    settings = get_settings()
    paths = ModelPaths(
        settings.gate2_model_dir,
        settings.cls4_model_dir,
        settings.seg2d_model_path,
        settings.cls2d_crop_model_dir,
    )
    return None if None in dataclasses.astuple(paths) else paths


FOLDERS = _folders()
pytestmark = pytest.mark.skipif(
    FOLDERS is None,
    reason="needs the real model files: set RUN_REAL_MODELS=1 and the four 2D paths",
)


@pytest.fixture(scope="module")
def models() -> LoadedModels:
    assert FOLDERS is not None
    torch.set_num_threads(4)
    return load_models(FOLDERS)


def _synthetic() -> dict[str, np.ndarray]:
    rng = np.random.default_rng(0)
    rows, columns = np.mgrid[:256, :256]
    head = (((rows - 128) / 100) ** 2 + ((columns - 128) / 80) ** 2 < 1).astype(np.float32) * 120
    return {
        "noise": rng.integers(0, 256, (300, 300), dtype=np.uint8),
        "black": np.zeros((200, 200), np.uint8),
        "ellipse": np.clip(head + rng.normal(0, 10, head.shape), 0, 255).astype(np.uint8),
        "wide": rng.integers(0, 256, (120, 400), dtype=np.uint8),
    }


def test_the_files_are_the_ones_in_the_manifest(models: LoadedModels) -> None:
    assert math.isclose(models.gate_threshold, 0.9975519776344299)
    assert math.isclose(models.temperature, 0.6108237321609229)
    assert models.crop_temperature == 0.8287
    assert len(models.classifiers) == len(models.crop_classifiers) == 5
    assert [r.sha256 for r in models.files] == [
        f.sha256
        for spec in (
            manifest.GATE,
            manifest.CLASSIFIER,
            manifest.SEGMENTER,
            manifest.CROP_CLASSIFIER,
        )
        for f in (*spec.weights, *([spec.results] if spec.results else []))
    ]


def test_shapes_and_ranges(models: LoadedModels) -> None:
    for picture in _synthetic().values():
        with torch.inference_mode():
            assert models.gate(gate_input(picture)).shape == (1, 1)
            for classifier in models.classifiers:
                assert classifier(classifier_input(picture)).shape == (1, 4)
        assert 0.0 <= gate_probability(models.gate, gate_input(picture)) <= 1.0
        probabilities = ensemble_probabilities(
            models.classifiers, classifier_input(picture), models.temperature
        )
        assert len(probabilities) == 4
        assert math.isclose(sum(probabilities), 1.0, abs_tol=1e-5)
        drawn = tumor_probability(models.segmenter, segmenter_input(picture))
        assert drawn.shape == (256, 256) and 0.0 <= drawn.min() <= drawn.max() <= 1.0
        middle = np.zeros(picture.shape, dtype=bool)
        middle[50:80, 60:90] = True
        types = type_probabilities(
            models.crop_classifiers, crop_input(picture, middle), models.crop_temperature
        )
        assert len(types) == 3 and math.isclose(sum(types), 1.0, abs_tol=1e-5)


def test_the_same_picture_gives_the_same_answer(models: LoadedModels) -> None:
    accept_all = dataclasses.replace(models, gate_threshold=0.0)
    for picture in _synthetic().values():
        for loaded in (models, accept_all):
            first, second = analyze_picture(loaded, picture), analyze_picture(loaded, picture)
            assert (first.finding, first.details) == (second.finding, second.details)
            assert np.array_equal(first.mask, second.mask)  # type: ignore[arg-type]


def test_noise_and_a_blank_image_are_not_taken_for_a_brain_mri(models: LoadedModels) -> None:
    pictures = _synthetic()
    for name in ("noise", "black"):
        assert analyze_picture(models, pictures[name]).finding == Finding(is_brain_mri=False), name


def test_the_worker_inference_process_with_the_real_files() -> None:
    assert FOLDERS is not None
    service = InferenceService(*dataclasses.astuple(FOLDERS))
    picture = _synthetic()["noise"]
    try:
        assert service.start() is True
        first, second = service.analyze(picture), service.analyze(picture)
    finally:
        service.close()
    assert first == second
    assert first.finding == Finding(is_brain_mri=False)
