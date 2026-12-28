"""The real 3D model files on this machine (D171). Skipped unless RUN_REAL_MODELS=1 and
SEG3D_MODEL_DIR and CLS3D_MODEL_DIR point at the model folders; CI has no model files.

Run locally (PowerShell, from backend/):
    $env:RUN_REAL_MODELS="1"; uv run pytest tests/test_real3d_local.py -v

Checks that the files are the ones in the manifest and that they load through the checked path.
Real cases are run with ml/evaluation/seg3d/run_case.py (results in that folder, D182).
"""

import os
from pathlib import Path

import pytest
import torch

from app.inference.real3d import manifest
from app.inference.real3d.loading import load_brain_mask, load_classifier, load_segmentation


def _folders() -> tuple[Path, Path] | None:
    if os.environ.get("RUN_REAL_MODELS") != "1":
        return None
    from app.core.config import get_settings

    settings = get_settings()
    if settings.seg3d_model_dir is None or settings.cls3d_model_dir is None:
        return None
    return settings.seg3d_model_dir, settings.cls3d_model_dir


FOLDERS = _folders()
pytestmark = pytest.mark.skipif(
    FOLDERS is None,
    reason="needs the real model files: set RUN_REAL_MODELS=1 and SEG3D_MODEL_DIR, CLS3D_MODEL_DIR",
)


def test_the_real_files_load_through_the_checked_path() -> None:
    assert FOLDERS is not None
    seg = load_segmentation(FOLDERS[0])
    cls = load_classifier(FOLDERS[1])
    assert seg.mirroring_axes == (0, 1, 2)
    assert len(seg.fold_weights) == len(manifest.SEGMENTATION.folds) == 2
    assert type(seg.network).__name__ == "PlainConvUNet"
    assert [r.sha256 for r in seg.files] == [
        f.sha256
        for f in (
            manifest.SEGMENTATION.plans,
            manifest.SEGMENTATION.dataset,
            manifest.SEGMENTATION.fingerprint,
            *manifest.SEGMENTATION.folds,
        )
    ]
    assert cls.temperature == pytest.approx(0.7584, abs=5e-5)
    with torch.inference_mode():
        assert cls.network(torch.zeros(1, 1, 96, 96, 96)).shape == (1, 3)


def test_the_real_brain_mask_model_loads() -> None:
    from app.core.config import get_settings

    folder = get_settings().hdbet_model_dir
    if folder is None:
        pytest.skip("needs HDBET_MODEL_DIR")
    model = load_brain_mask(folder)
    assert model is not None
    assert [r.sha256 for r in model.files] == [
        f.sha256
        for f in (
            manifest.BRAIN_MASK.plans,
            manifest.BRAIN_MASK.dataset,
            manifest.BRAIN_MASK.fingerprint,
            manifest.BRAIN_MASK.weights,
        )
    ]
