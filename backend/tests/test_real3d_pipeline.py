"""The real 3D analysis from file bytes to facts card in CI, with tiny models (M-3D step 5).

The real model files cannot be in CI. Here the real code runs with a tiny nnU-Net plan and MONAI's
DenseNet121, loaded through the checked loader: cleaning, nnU-Net's own preprocessing and sliding
window with both folds and mirroring, speck removal, the real SRI24 atlas, the classifier with its
temperature, and the inference process's messages. The networks' last layer is set to a constant,
so every voxel of the brain box gets a known label: nnU-Net crops to the voxels that are not zero,
so the outline must be exactly the box, on the right side and not mirrored or transposed.
Synthetic volumes only.
"""

import io
import json
import uuid
from pathlib import Path
from typing import Any

import nibabel as nib
import numpy as np
import numpy.typing as npt
import pytest
import torch

from app.cgvm import registration
from app.cgvm.atlas import ATLAS_DIR, MAP_FILE
from app.inference.contract import Hemisphere, TumorLabel, build_facts_card
from app.inference.real3d import predict
from app.inference.real3d.loading import load_classifier, load_segmentation
from app.models import InputType, UploadFormat
from app.worker import inference3d_server
from app.worker.inference3d_protocol import Progress, read_study_message
from app.worker.inference_protocol import read_header, write_message
from app.worker.parsing.clean import CleanedStudy, clean_study
from tests.test_real3d_loading import (
    DATASET,
    _checkpoint,
    _network_state,
    _tiny_plans,
    _write_cls,
    _write_seg,
)

OPTIONS = predict.Options("cpu", "on")
GRID = nib.Nifti1Image.from_filename(ATLAS_DIR / MAP_FILE)
SHAPE = (240, 240, 155)
assert GRID.shape == SHAPE
# Brain boxes on the SRI24 grid (RAS: small x is left), of three different lengths.
LEFT = (slice(50, 74), slice(110, 130), slice(70, 86))
RIGHT = (slice(166, 190), slice(110, 130), slice(70, 86))

CORE, EDEMA, NOTHING = (10.0, 10.0), (10.0, -10.0), (-10.0, -10.0)  # whole tumor, tumor core


def models(folder: Path, bias: tuple[float, float]) -> predict.Models:
    """Networks that give every voxel these logits, through the checked loader."""
    plans = _tiny_plans()
    files = {
        "plans.json": json.dumps(plans).encode(),
        "dataset.json": json.dumps(DATASET).encode(),
        "dataset_fingerprint.json": b"{}",
    }
    for fold in (0, 1):
        state = _network_state(plans, fold)
        last = [k for k in state if ".seg_layers." in k]
        assert len(last) == 2
        for key in last:
            state[key] = torch.tensor(bias) if key.endswith("bias") else state[key] * 0
        files[f"fold_{fold}/checkpoint_final.pth"] = _checkpoint(plans, fold, network_weights=state)
    seg, cls = folder / "seg", folder / "cls"
    seg.mkdir()
    cls.mkdir()
    return predict.Models(
        load_segmentation(seg, _write_seg(seg, files)), load_classifier(cls, _write_cls(cls))
    )


def nifti(box: tuple[slice, slice, slice], seed: int | None) -> bytes:
    """Noise in the box, zero outside; `seed` None: an empty file."""
    voxels = np.zeros(SHAPE, dtype=np.float32)
    if seed is not None:
        size = tuple(s.stop - s.start for s in box)
        voxels[box] = np.random.default_rng(seed).uniform(100, 900, size)
    data: bytes = nib.Nifti1Image(voxels, GRID.affine).to_bytes()
    return data


def study(box: tuple[slice, slice, slice], *, t2_seed: int | None = 1) -> CleanedStudy:
    return clean_study(
        (UploadFormat.NIFTI, nifti(box, 0)), (UploadFormat.NIFTI, nifti(box, t2_seed))
    )


def expected(box: tuple[slice, slice, slice], label: int) -> npt.NDArray[np.uint8]:
    labels = np.zeros(SHAPE, dtype=np.uint8)
    labels[box] = label
    return labels


@pytest.fixture(autouse=True)
def on_the_atlas(monkeypatch: pytest.MonkeyPatch) -> None:
    """A box of noise cannot be aligned to a brain. Its place on the atlas is taken as it is stored;
    the alignment has its own tests (tests/test_cgvm_registration.py)."""

    def align(*args: Any, **kwargs: Any) -> registration.Alignment:
        return registration.Alignment(np.eye(4)[:3], 0.95, 0.95, disagreement_mm=0.0, scale=1.0)

    monkeypatch.setattr(registration, "align", align)


def analyse(tiny: predict.Models, cleaned: CleanedStudy) -> predict.Real3dResult:
    return predict.analyze_study(
        tiny,
        cleaned.t1c.pixels,
        cleaned.t2_voxels,
        cleaned.affine,
        cleaned.orientation_known,
        options=predict.Options("cpu", "on"),
    )


@pytest.fixture(scope="module")
def core_models(tmp_path_factory: pytest.TempPathFactory) -> predict.Models:
    return models(tmp_path_factory.mktemp("core"), CORE)


@pytest.mark.parametrize(("box", "side"), [(LEFT, Hemisphere.LEFT), (RIGHT, Hemisphere.RIGHT)])
def test_a_study_from_its_bytes_to_the_facts_card(
    core_models: predict.Models, box: tuple[slice, slice, slice], side: Hemisphere
) -> None:
    result = analyse(core_models, study(box))
    np.testing.assert_array_equal(result.labels, expected(box, 1))
    assert result.finding.hemisphere is side
    assert result.finding.regions
    volume = 24 * 20 * 16 / 1000  # 1 mm voxels
    assert result.finding.volume_ml == pytest.approx(volume, abs=0.05)
    assert result.details["volumes"]["whole_tumor_ml"] == pytest.approx(volume, abs=0.01)
    assert result.details["location"]["verified"] is True
    classifier = result.details["classifier"]
    assert classifier["calibrated"] is True
    assert classifier["temperature"] == 0.76
    assert sum(classifier["probabilities"].values()) == pytest.approx(1)
    assert result.finding.confidence == max(classifier["probabilities"].values())
    json.dumps(result.details, allow_nan=False)  # it is stored as JSON

    card = build_facts_card(
        InputType.VOLUME_3D,
        result.finding,
        mask_id=uuid.uuid4(),
        uncertain_threshold=0.7,
        orientation_missing=False,
    )
    assert card.tumor_present is True
    assert card.hemisphere is side


@pytest.mark.parametrize("t2", ["empty", "missing"])
def test_a_study_with_an_empty_or_missing_t2_is_analysed(
    core_models: predict.Models, t2: str
) -> None:
    """nnU-Net gets a T2 of zeros, as for its training cases without one (D181)."""
    cleaned = (
        study(LEFT, t2_seed=None)
        if t2 == "empty"
        else clean_study((UploadFormat.NIFTI, nifti(LEFT, 0)), None)
    )
    assert not cleaned.t2_voxels.any()
    result = analyse(core_models, cleaned)
    np.testing.assert_array_equal(result.labels, expected(LEFT, 1))
    assert result.finding.hemisphere is Hemisphere.LEFT


def test_the_two_channels_are_whole_tumor_and_core(tmp_path: Path) -> None:
    """Whole tumor without core is edema (label 2): the facts card's core volume is then 0."""
    result = analyse(models(tmp_path, EDEMA), study(LEFT))
    np.testing.assert_array_equal(result.labels, expected(LEFT, 2))
    assert result.details["volumes"]["tumor_core_ml"] == 0
    assert result.finding.volume_ml == 0
    assert result.finding.hemisphere is Hemisphere.LEFT  # measured on the whole tumor


def test_no_tumor_through_the_inference_process(tmp_path: Path) -> None:
    messages = _served(models(tmp_path, NOTHING), study(LEFT))
    reply, labels = messages[-1]
    assert reply.ok
    assert reply.finding.label is TumorLabel.NO_TUMOR
    assert reply.finding.confidence > 0.99
    assert labels == b""


def test_a_tumor_through_the_inference_process(core_models: predict.Models) -> None:
    messages = _served(core_models, study(RIGHT))
    steps = [m.progress for m in messages if isinstance(m, Progress)]
    assert list(dict.fromkeys(steps)) == ["segmenting", "classifying", "measuring"]
    reply, labels = messages[-1]
    assert reply.ok
    assert reply.finding.hemisphere is Hemisphere.RIGHT
    grid = np.frombuffer(labels, dtype=np.uint8).reshape(SHAPE)
    np.testing.assert_array_equal(grid, expected(RIGHT, 1))


def _served(tiny: predict.Models, cleaned: CleanedStudy) -> list[Any]:
    """One study through inference3d_server.serve, read back as the worker reads it."""
    request, out = io.BytesIO(), io.BytesIO()
    write_message(
        request,
        {
            "shape": list(SHAPE),
            "affine": [float(v) for v in cleaned.affine.ravel()],
            "orientation_known": cleaned.orientation_known,
        },
        np.ascontiguousarray(cleaned.t1c.pixels, dtype=np.float32).tobytes()
        + cleaned.t2_voxels.tobytes(),
    )
    request.seek(0)
    threads = torch.get_num_threads()
    try:
        assert inference3d_server.serve(lambda: tiny, request, out, options=OPTIONS) == 0
    finally:
        torch.set_num_threads(threads)
    out.seek(0)
    assert json.loads(read_header(out)) == {"ready": True}
    messages: list[Any] = []
    while out.tell() < len(out.getvalue()):
        messages.append(read_study_message(out))
    return messages
