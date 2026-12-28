"""Loading the real 3D models without the real weights (CI cannot hold them; D171, as D158).

A tiny nnU-Net plan (the real architecture class, 2 stages, 4 and 8 features) and MONAI's
DenseNet121, both with random weights, saved in the real file layout with a manifest of their own
SHA-256. The real loading code runs on them: checksums, the weights_only load with only numpy's
scalar and dtype allowed, the checks on each checkpoint (trainer, final epoch, configuration,
embedded plans and dataset), strict keys, and every refusal. The real files are checked by
tests/test_real3d_local.py (skipped in CI).
"""

import copy
import hashlib
import io
import json
import pickle
import re
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch
from monai.networks.nets.densenet import DenseNet121

from app.inference.contract import TumorLabel
from app.inference.real2d.loading import ModelUnavailableError, UnavailableReason
from app.inference.real3d import manifest
from app.inference.real3d.loading import load_brain_mask, load_classifier, load_segmentation
from app.inference.real3d.manifest import BrainMaskSpec, Cls3dSpec, ModelFile, Seg3dSpec

TRAINING = Path(__file__).resolve().parents[2] / "ml" / "training"

DATASET: dict[str, Any] = {
    "channel_names": {"0": "T1C", "1": "T2"},
    "labels": {"background": 0, "whole_tumor": [1, 2], "tumor_core": 1},
    "regions_class_order": [2, 1],
    "numTraining": 4,
    "file_ending": ".nii.gz",
    "overwrite_image_reader_writer": "NibabelIOWithReorient",
}


def _tiny_plans() -> dict[str, Any]:
    arch = {
        "network_class_name": "dynamic_network_architectures.architectures.unet.PlainConvUNet",
        "arch_kwargs": {
            "n_stages": 2,
            "features_per_stage": [4, 8],
            "conv_op": "torch.nn.modules.conv.Conv3d",
            "kernel_sizes": [[3, 3, 3], [3, 3, 3]],
            "strides": [[1, 1, 1], [2, 2, 2]],
            "n_conv_per_stage": [1, 1],
            "n_conv_per_stage_decoder": [1],
            "conv_bias": True,
            "norm_op": "torch.nn.modules.instancenorm.InstanceNorm3d",
            "norm_op_kwargs": {"eps": 1e-05, "affine": True},
            "dropout_op": None,
            "dropout_op_kwargs": None,
            "nonlin": "torch.nn.LeakyReLU",
            "nonlin_kwargs": {"inplace": True},
        },
        "_kw_requires_import": ["conv_op", "norm_op", "dropout_op", "nonlin"],
    }
    return {
        "dataset_name": "Dataset999_Tiny",
        "plans_name": "nnUNetPlans",
        "original_median_spacing_after_transp": [1.0, 1.0, 1.0],
        "original_median_shape_after_transp": [16, 16, 16],
        "image_reader_writer": "NibabelIOWithReorient",
        "transpose_forward": [0, 1, 2],
        "transpose_backward": [0, 1, 2],
        "configurations": {
            "3d_fullres": {
                "data_identifier": "nnUNetPlans_3d_fullres",
                "preprocessor_name": "DefaultPreprocessor",
                "batch_size": 2,
                "patch_size": [16, 16, 16],
                "median_image_size_in_voxels": [16.0, 16.0, 16.0],
                "spacing": [1.0, 1.0, 1.0],
                "normalization_schemes": ["ZScoreNormalization", "ZScoreNormalization"],
                "use_mask_for_norm": [True, True],
                "resampling_fn_data": "resample_data_or_seg_to_shape",
                "resampling_fn_seg": "resample_data_or_seg_to_shape",
                "resampling_fn_data_kwargs": {"is_seg": False, "order": 3, "order_z": 0},
                "resampling_fn_seg_kwargs": {"is_seg": True, "order": 1, "order_z": 0},
                "resampling_fn_probabilities": "resample_data_or_seg_to_shape",
                "resampling_fn_probabilities_kwargs": {"is_seg": False, "order": 1, "order_z": 0},
                "architecture": arch,
                "batch_dice": False,
            }
        },
        "experiment_planner_used": "ExperimentPlanner",
        "label_manager": "LabelManager",
        "foreground_intensity_properties_per_channel": {"0": {}, "1": {}},
    }


def _network_state(plans: dict[str, Any], seed: int) -> dict[str, torch.Tensor]:
    from nnunetv2.training.nnUNetTrainer.nnUNetTrainer import nnUNetTrainer
    from nnunetv2.utilities.plans_handling.plans_handler import PlansManager

    torch.manual_seed(seed)
    manager = PlansManager(plans)
    network = nnUNetTrainer.build_network_architecture(
        manager, manager.get_configuration("3d_fullres"), 2, 2, enable_deep_supervision=False
    )
    state: dict[str, torch.Tensor] = network.state_dict()
    return state


def _checkpoint(plans: dict[str, Any], fold: int, **changes: Any) -> bytes:
    content: dict[str, Any] = {
        "network_weights": _network_state(plans, fold),
        "optimizer_state": {},
        "grad_scaler_state": None,
        # numpy numbers, as in nnU-Net's training log: the reason for the two allowed types
        "logging": {"mean_fg_dice": [np.float64(0.5), np.float32(0.6)], "epoch": [np.int64(3)]},
        "_best_ema": np.float64(0.7),
        "current_epoch": 250,
        "init_args": {
            "plans": plans,
            "configuration": "3d_fullres",
            "fold": fold,
            "dataset_json": DATASET,
            "device": torch.device("cuda"),
        },
        "trainer_name": "nnUNetTrainer_NSA250",
        "inference_allowed_mirroring_axes": (0, 1, 2),
    }
    content.update(changes)
    buffer = io.BytesIO()
    torch.save(content, buffer)
    return buffer.getvalue()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_seg(folder: Path, files: dict[str, bytes]) -> Seg3dSpec:
    for relative, data in files.items():
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        (folder / relative).write_bytes(data)
    return Seg3dSpec(
        name="tiny-seg",
        version="test",
        plans=ModelFile("plans.json", _sha(files["plans.json"])),
        dataset=ModelFile("dataset.json", _sha(files["dataset.json"])),
        fingerprint=ModelFile("dataset_fingerprint.json", _sha(files["dataset_fingerprint.json"])),
        folds=tuple(
            ModelFile(
                f"fold_{k}/checkpoint_final.pth", _sha(files[f"fold_{k}/checkpoint_final.pth"])
            )
            for k in (0, 1)
        ),
        configuration="3d_fullres",
        trainer_name="nnUNetTrainer_NSA250",
        epochs=250,
    )


@pytest.fixture(scope="module")
def seg_files() -> dict[str, bytes]:
    plans = _tiny_plans()
    return {
        "plans.json": json.dumps(plans).encode(),
        "dataset.json": json.dumps(DATASET).encode(),
        "dataset_fingerprint.json": b"{}",
        "fold_0/checkpoint_final.pth": _checkpoint(plans, 0),
        "fold_1/checkpoint_final.pth": _checkpoint(plans, 1),
    }


def _refusal(folder: Path, spec: Seg3dSpec) -> UnavailableReason:
    with pytest.raises(ModelUnavailableError) as caught:
        load_segmentation(folder, spec)
    return caught.value.reason


# ---------------------------------------------------------------- the manifest


def test_the_manifest_matches_the_training_scripts() -> None:
    kaggle = (TRAINING / "nnunet3d_kaggle.py").read_text(encoding="utf-8")
    colab = (TRAINING / "nnunet3d_colab.py").read_text(encoding="utf-8")
    cls3d = (TRAINING / "cls3d_train.py").read_text(encoding="utf-8")
    assert manifest.SEGMENTATION.trainer_name == "nnUNetTrainer_NSA250"
    for script in (kaggle, colab):
        assert "class nnUNetTrainer_NSA250(nnUNetTrainer)" in script
        assert f"self.num_epochs = {manifest.SEGMENTATION.epochs}" in script
    assert '"channel_names": {"0": "T1C", "1": "T2"}' in kaggle
    assert '"regions_class_order": [2, 1]' in kaggle
    assert '"overwrite_image_reader_writer": "NibabelIOWithReorient"' in kaggle
    assert 'TUM = ["glioma", "meningioma", "pituitary"]' in cls3d
    assert manifest.CLASS_ORDER == (TumorLabel.GLIOMA, TumorLabel.MENINGIOMA, TumorLabel.PITUITARY)
    assert re.search(r"SEED, CUBE, CACHE.*= 42, 96,", cls3d)
    assert manifest.CLS3D_CUBE == 96
    assert [f.relative for f in manifest.SEGMENTATION.folds] == [
        "fold_0/checkpoint_final.pth",
        "fold_1/checkpoint_final.pth",
    ]
    for item in (
        manifest.SEGMENTATION.plans,
        manifest.SEGMENTATION.dataset,
        manifest.SEGMENTATION.fingerprint,
        *manifest.SEGMENTATION.folds,
        manifest.CLASSIFIER.weights,
        manifest.CLASSIFIER.results,
        manifest.CLASSIFIER.calibration,
    ):
        assert re.fullmatch(r"[0-9a-f]{64}", item.sha256)


def test_the_locked_test_cases_are_not_in_the_nnunet_training_folders() -> None:
    """The split is made from cases.csv: only "trainval" goes to imagesTr/labelsTr (seen by the
    folds); every other case goes to imagesTs/labelsTs, which nnU-Net never trains on."""
    kaggle = (TRAINING / "nnunet3d_kaggle.py").read_text(encoding="utf-8")
    assert 'tr = r.split == "trainval"' in kaggle
    assert 'D / ("imagesTr" if tr else "imagesTs")' in kaggle
    assert 'D / ("labelsTr" if tr else "labelsTs")' in kaggle
    assert (
        '"numTraining": n_tr' in kaggle
        and 'n_tr = int((cases.split == "trainval").sum())' in kaggle
    )


# ---------------------------------------------------------------- segmentation


def test_the_tiny_ensemble_loads(seg_files: dict[str, bytes], tmp_path: Path) -> None:
    spec = _write_seg(tmp_path, seg_files)
    model = load_segmentation(tmp_path, spec)
    assert model.mirroring_axes == (0, 1, 2)
    assert len(model.fold_weights) == 2
    assert model.trainer_name == "nnUNetTrainer_NSA250"
    assert not model.network.training
    assert all(not p.requires_grad for p in model.network.parameters())
    assert [r.file for r in model.files] == [
        "plans.json",
        "dataset.json",
        "dataset_fingerprint.json",
        "fold_0/checkpoint_final.pth",
        "fold_1/checkpoint_final.pth",
    ]
    # the folds are different weight sets, and the network holds fold 0's
    key = next(iter(model.fold_weights[0]))
    assert not torch.equal(model.fold_weights[0][key], model.fold_weights[1][key])
    assert torch.equal(model.network.state_dict()[key], model.fold_weights[0][key])


def test_no_folder_is_not_configured(seg_files: dict[str, bytes], tmp_path: Path) -> None:
    spec = _write_seg(tmp_path, seg_files)
    with pytest.raises(ModelUnavailableError) as caught:
        load_segmentation(None, spec)
    assert caught.value.reason is UnavailableReason.NOT_CONFIGURED


@pytest.mark.parametrize(
    "missing", ["plans.json", "dataset_fingerprint.json", "fold_1/checkpoint_final.pth"]
)
def test_a_missing_file_is_refused(
    seg_files: dict[str, bytes], tmp_path: Path, missing: str
) -> None:
    spec = _write_seg(tmp_path, seg_files)
    (tmp_path / missing).unlink()
    assert _refusal(tmp_path, spec) is UnavailableReason.FILE_MISSING


@pytest.mark.parametrize("changed", ["dataset.json", "fold_0/checkpoint_final.pth"])
def test_a_changed_file_is_refused(
    seg_files: dict[str, bytes], tmp_path: Path, changed: str
) -> None:
    spec = _write_seg(tmp_path, seg_files)
    data = bytearray((tmp_path / changed).read_bytes())
    data[len(data) // 2] ^= 1
    (tmp_path / changed).write_bytes(bytes(data))
    assert _refusal(tmp_path, spec) is UnavailableReason.CHECKSUM_MISMATCH


def test_a_checkpoint_with_code_in_it_is_refused_not_run(
    seg_files: dict[str, bytes], tmp_path: Path
) -> None:
    class Payload:
        def __reduce__(self) -> tuple[object, tuple[str]]:
            return (print, ("this must never run",))

    buffer = io.BytesIO()
    torch.save({"network_weights": Payload()}, buffer, pickle_module=pickle)
    files = dict(seg_files, **{"fold_1/checkpoint_final.pth": buffer.getvalue()})
    spec = _write_seg(tmp_path, files)  # the manifest names this very file
    assert _refusal(tmp_path, spec) is UnavailableReason.LOAD_FAILED


@pytest.mark.parametrize(
    "changes",
    [
        {"current_epoch": 240},  # not the final checkpoint
        {"trainer_name": "nnUNetTrainer"},
        {"inference_allowed_mirroring_axes": (0, 1)},  # differs from fold 0
        {"inference_allowed_mirroring_axes": [0, 1, 2]},  # not a tuple
        {"network_weights": None},
    ],
)
def test_a_checkpoint_that_is_not_the_runs_final_one_is_refused(
    seg_files: dict[str, bytes], tmp_path: Path, changes: dict[str, Any]
) -> None:
    plans = json.loads(seg_files["plans.json"])
    files = dict(seg_files, **{"fold_1/checkpoint_final.pth": _checkpoint(plans, 1, **changes)})
    assert _refusal(tmp_path, _write_seg(tmp_path, files)) is UnavailableReason.LOAD_FAILED


def test_a_checkpoint_from_other_plans_or_another_dataset_is_refused(
    seg_files: dict[str, bytes], tmp_path: Path
) -> None:
    plans = json.loads(seg_files["plans.json"])
    other_plans = copy.deepcopy(plans)
    other_plans["configurations"]["3d_fullres"]["patch_size"] = [32, 32, 32]
    other_dataset = dict(DATASET, numTraining=5)
    for init_args in (
        {"plans": other_plans, "configuration": "3d_fullres", "dataset_json": DATASET},
        {"plans": plans, "configuration": "3d_lowres", "dataset_json": DATASET},
        {"plans": plans, "configuration": "3d_fullres", "dataset_json": other_dataset},
    ):
        files = dict(
            seg_files, **{"fold_0/checkpoint_final.pth": _checkpoint(plans, 0, init_args=init_args)}
        )
        folder = tmp_path / str(len(list(tmp_path.iterdir())))
        assert _refusal(folder, _write_seg(folder, files)) is UnavailableReason.LOAD_FAILED


def test_weights_that_do_not_fit_the_plans_are_refused(
    seg_files: dict[str, bytes], tmp_path: Path
) -> None:
    plans = json.loads(seg_files["plans.json"])
    bigger = copy.deepcopy(plans)
    bigger["configurations"]["3d_fullres"]["architecture"]["arch_kwargs"]["features_per_stage"] = [
        8,
        16,
    ]
    files = dict(
        seg_files,
        **{
            "fold_1/checkpoint_final.pth": _checkpoint(
                plans, 1, network_weights=_network_state(bigger, 1)
            )
        },
    )
    assert _refusal(tmp_path, _write_seg(tmp_path, files)) is UnavailableReason.LOAD_FAILED


@pytest.mark.parametrize(
    "change",
    [
        {"channel_names": {"0": "T2", "1": "T1C"}},  # channels swapped
        {"labels": {"background": 0, "tumor": 1}},
        {"regions_class_order": [1, 2]},
        {"overwrite_image_reader_writer": "SimpleITKIO"},
    ],
)
def test_a_dataset_description_that_says_something_else_is_refused(
    seg_files: dict[str, bytes], tmp_path: Path, change: dict[str, Any]
) -> None:
    files = dict(seg_files, **{"dataset.json": json.dumps(dict(DATASET, **change)).encode()})
    assert _refusal(tmp_path, _write_seg(tmp_path, files)) is UnavailableReason.BAD_RESULTS_FILE


def test_plans_that_are_not_json_are_refused(seg_files: dict[str, bytes], tmp_path: Path) -> None:
    files = dict(seg_files, **{"plans.json": b"not json"})
    assert _refusal(tmp_path, _write_seg(tmp_path, files)) is UnavailableReason.BAD_RESULTS_FILE


# ---------------------------------------------------------------- classifier


def _write_cls(folder: Path) -> Cls3dSpec:
    """A classifier folder with random weights, and its manifest."""
    torch.manual_seed(0)
    buffer = io.BytesIO()
    torch.save(DenseNet121(spatial_dims=3, in_channels=1, out_channels=3).state_dict(), buffer)
    (folder / "model_cls3d.pt").write_bytes(buffer.getvalue())
    (folder / "results_cls3d.json").write_bytes(b'{"test_balanced_accuracy": 0.9}')
    (folder / "calibration_cls3d.json").write_bytes(b'{"temperature": 0.76, "n_validation": 9}')
    return Cls3dSpec(
        name="tiny-cls",
        version="test",
        weights=ModelFile("model_cls3d.pt", _sha(buffer.getvalue())),
        results=ModelFile("results_cls3d.json", _sha((folder / "results_cls3d.json").read_bytes())),
        calibration=ModelFile(
            "calibration_cls3d.json", _sha((folder / "calibration_cls3d.json").read_bytes())
        ),
        temperature=0.76,
    )


@pytest.fixture(scope="module")
def cls_folder(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Cls3dSpec]:
    folder = tmp_path_factory.mktemp("cls3d")
    return folder, _write_cls(folder)


def test_the_classifier_loads(cls_folder: tuple[Path, Cls3dSpec]) -> None:
    folder, spec = cls_folder
    model = load_classifier(folder, spec)
    assert not model.network.training
    with torch.inference_mode():
        out = model.network(torch.zeros(1, 1, 32, 32, 32))
    assert out.shape == (1, 3)
    assert [r.file for r in model.files] == [
        "model_cls3d.pt",
        "results_cls3d.json",
        "calibration_cls3d.json",
    ]
    assert model.temperature == 0.76


@pytest.mark.parametrize(
    "content",
    [
        b'{"temperature": 0.9}',  # not the temperature the manifest names
        b'{"temperature": "0.76"}',
        b'{"temperature": true}',
        b'{"temperature": NaN}',
        b'{"T": 0.76}',
        b"[0.76]",
        b"not json",
    ],
)
def test_a_calibration_file_that_says_something_else_is_refused(
    cls_folder: tuple[Path, Cls3dSpec], tmp_path: Path, content: bytes
) -> None:
    folder, spec = cls_folder
    shutil.copytree(folder, tmp_path, dirs_exist_ok=True)
    (tmp_path / "calibration_cls3d.json").write_bytes(content)
    spec = replace(spec, calibration=ModelFile("calibration_cls3d.json", _sha(content)))
    with pytest.raises(ModelUnavailableError) as caught:
        load_classifier(tmp_path, spec)
    assert caught.value.reason is UnavailableReason.BAD_RESULTS_FILE


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (None, UnavailableReason.FILE_MISSING),
        (b'{"temperature": 0.7600}', UnavailableReason.CHECKSUM_MISMATCH),
    ],
)
def test_a_missing_or_changed_calibration_file_is_refused(
    cls_folder: tuple[Path, Cls3dSpec],
    tmp_path: Path,
    change: bytes | None,
    reason: UnavailableReason,
) -> None:
    """No fallback to uncalibrated numbers."""
    folder, spec = cls_folder
    shutil.copytree(folder, tmp_path, dirs_exist_ok=True)
    (tmp_path / "calibration_cls3d.json").unlink()
    if change is not None:
        (tmp_path / "calibration_cls3d.json").write_bytes(change)
    with pytest.raises(ModelUnavailableError) as caught:
        load_classifier(tmp_path, spec)
    assert caught.value.reason is reason


def test_a_classifier_with_another_number_of_classes_is_refused(
    cls_folder: tuple[Path, Cls3dSpec], tmp_path: Path
) -> None:
    folder, spec = cls_folder
    shutil.copytree(folder, tmp_path, dirs_exist_ok=True)
    buffer = io.BytesIO()
    torch.save(DenseNet121(spatial_dims=3, in_channels=1, out_channels=4).state_dict(), buffer)
    (tmp_path / "model_cls3d.pt").write_bytes(buffer.getvalue())
    spec = replace(spec, weights=ModelFile("model_cls3d.pt", _sha(buffer.getvalue())))
    with pytest.raises(ModelUnavailableError) as caught:
        load_classifier(tmp_path, spec)
    assert caught.value.reason is UnavailableReason.LOAD_FAILED


def test_a_changed_classifier_file_and_no_folder_are_refused(
    cls_folder: tuple[Path, Cls3dSpec], tmp_path: Path
) -> None:
    folder, spec = cls_folder
    with pytest.raises(ModelUnavailableError) as caught:
        load_classifier(None, spec)
    assert caught.value.reason is UnavailableReason.NOT_CONFIGURED
    shutil.copy(folder / "model_cls3d.pt", tmp_path / "model_cls3d.pt")
    (tmp_path / "results_cls3d.json").write_bytes(b'{"changed": true}')
    with pytest.raises(ModelUnavailableError) as caught:
        load_classifier(tmp_path, spec)
    assert caught.value.reason is UnavailableReason.CHECKSUM_MISMATCH


# ---------------------------------------------------------------- HD-BET (D239)


@pytest.fixture
def brain_folder(tmp_path: Path) -> tuple[Path, BrainMaskSpec]:
    """A tiny network in HD-BET's file layout: one fold, trained on all cases."""
    plans = _tiny_plans()
    files = {
        "plans.json": json.dumps(plans).encode(),
        "dataset.json": json.dumps(
            {**DATASET, "labels": {"background": 0, "brain": 1}, "regions_class_order": None}
        ).encode(),
        "dataset_fingerprint.json": b"{}",
        "fold_all/checkpoint_final.pth": _checkpoint(plans, 0),
    }
    for relative, data in files.items():
        (tmp_path / relative).parent.mkdir(exist_ok=True)
        (tmp_path / relative).write_bytes(data)
    plans_file, dataset, fingerprint, weights = (ModelFile(k, _sha(v)) for k, v in files.items())
    return tmp_path, BrainMaskSpec(
        name="tiny-brain",
        version="test",
        plans=plans_file,
        dataset=dataset,
        fingerprint=fingerprint,
        weights=weights,
        configuration="3d_fullres",
        trainer_name="nnUNetTrainer_NSA250",
        epochs=250,
    )


def test_the_brain_mask_model_loads(brain_folder: tuple[Path, BrainMaskSpec]) -> None:
    model = load_brain_mask(*brain_folder)
    assert model is not None
    assert not model.network.training
    assert len(model.files) == 4


def test_without_a_folder_there_is_no_brain_mask_model() -> None:
    assert load_brain_mask(None) is None


def test_a_changed_brain_mask_file_is_refused(brain_folder: tuple[Path, BrainMaskSpec]) -> None:
    folder, spec = brain_folder
    with (folder / "fold_all/checkpoint_final.pth").open("ab") as f:
        f.write(b"x")
    with pytest.raises(ModelUnavailableError) as refused:
        load_brain_mask(folder, spec)
    assert refused.value.reason is UnavailableReason.CHECKSUM_MISMATCH


def test_a_brain_mask_checkpoint_of_another_run_is_refused(
    brain_folder: tuple[Path, BrainMaskSpec],
) -> None:
    folder, spec = brain_folder
    with pytest.raises(ModelUnavailableError) as refused:
        load_brain_mask(folder, replace(spec, epochs=4000))
    assert refused.value.reason is UnavailableReason.LOAD_FAILED
