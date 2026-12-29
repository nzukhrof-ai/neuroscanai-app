"""Loading the real 3D models once, refusing anything that is not exactly the known files (D171).

The same rules as the 2D models (D153): every file must exist and have the SHA-256 in the manifest,
then it is parsed. nnU-Net checkpoints hold, beside the weights, the training log with numpy numbers
in it, so `torch.load(weights_only=True)` is given exactly two extra types it may build: numpy's
scalar and dtype (no code is run; anything else is still refused). nnU-Net's own loader uses
`weights_only=False` and imports the trainer class named in the checkpoint; neither happens here:
the network is built from plans.json with nnU-Net's standard builder (the custom trainer
nnUNetTrainer_NSA250 only changes the number of epochs, see ml/training/nnunet3d_kaggle.py).

Each checkpoint must be the final one of its fold (epoch 250, the manifest's trainer name and
configuration) and carry the same plans and dataset description as the files beside it. Any failure
raises ModelUnavailableError with a fixed reason; there is no fallback.

This module imports torch, nnU-Net and MONAI: only the inference process imports it.
"""

import hashlib
import io
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
from monai.networks.nets.densenet import DenseNet121
from nnunetv2.training.nnUNetTrainer.nnUNetTrainer import nnUNetTrainer
from nnunetv2.utilities.label_handling.label_handling import determine_num_input_channels
from nnunetv2.utilities.plans_handling.plans_handler import (
    ConfigurationManager,
    PlansManager,
)
from numpy._core.multiarray import scalar as numpy_scalar

from app.inference.real2d.loading import FileRecord, ModelUnavailableError, UnavailableReason
from app.inference.real3d.manifest import (
    BRAIN_MASK,
    CHANNELS,
    CLASS_ORDER,
    CLASSIFIER,
    LABELS,
    READER,
    REGIONS_CLASS_ORDER,
    SEGMENTATION,
    TEMPERATURE_TOLERANCE,
    BrainMaskSpec,
    Cls3dSpec,
    ModelFile,
    Seg3dSpec,
)

MAX_MODEL_FILE_BYTES = 512 * 1024 * 1024
MAX_JSON_FILE_BYTES = 2 * 1024 * 1024

# The only non-tensor types a checkpoint may contain (numbers in nnU-Net's training log).
_CHECKPOINT_SAFE_GLOBALS: list[Any] = [
    numpy_scalar,
    (numpy_scalar, "numpy.core.multiarray.scalar"),  # its name before numpy 2 (HD-BET's file)
    np.dtype,
    np.dtypes.Float64DType,
    np.dtypes.Float32DType,
    np.dtypes.Int64DType,
]


@dataclass(frozen=True)
class Segmentation:
    """The nnU-Net ensemble: one network, one weight set per fold."""

    network: torch.nn.Module
    fold_weights: tuple[dict[str, torch.Tensor], ...]
    plans_manager: PlansManager
    configuration_manager: ConfigurationManager
    dataset_json: dict[str, Any]
    trainer_name: str
    mirroring_axes: tuple[int, ...]
    files: tuple[FileRecord, ...]


@dataclass(frozen=True)
class Classifier:
    network: torch.nn.Module
    temperature: float  # the mean logits are divided by it before softmax (D180)
    files: tuple[FileRecord, ...]


def _read_checked(folder: Path, model: str, item: ModelFile, max_bytes: int) -> bytes:
    path = folder / item.relative
    try:
        if not path.is_file() or path.stat().st_size > max_bytes:
            raise ModelUnavailableError(UnavailableReason.FILE_MISSING, model)
        data = path.read_bytes()
    except OSError as exc:
        raise ModelUnavailableError(UnavailableReason.FILE_MISSING, model) from exc
    if hashlib.sha256(data).hexdigest() != item.sha256:
        raise ModelUnavailableError(UnavailableReason.CHECKSUM_MISMATCH, model)
    return data


def _json(data: bytes, model: str) -> dict[str, Any]:
    try:
        parsed = json.loads(data)
    except ValueError as exc:
        raise ModelUnavailableError(UnavailableReason.BAD_RESULTS_FILE, model) from exc
    if not isinstance(parsed, dict):
        raise ModelUnavailableError(UnavailableReason.BAD_RESULTS_FILE, model)
    return parsed


def _check_dataset(dataset: dict[str, Any], model: str) -> None:
    channels = dataset.get("channel_names")
    if (
        not isinstance(channels, dict)
        or tuple(channels.get(str(i)) for i in range(len(channels))) != CHANNELS
        or dataset.get("labels") != LABELS
        or dataset.get("regions_class_order") != REGIONS_CLASS_ORDER
        or dataset.get("overwrite_image_reader_writer") != READER
    ):
        raise ModelUnavailableError(UnavailableReason.BAD_RESULTS_FILE, model)


def _checkpoint(data: bytes, model: str) -> dict[str, Any]:
    try:
        with torch.serialization.safe_globals(_CHECKPOINT_SAFE_GLOBALS):
            # Safe: the bytes passed their SHA-256 check; weights_only refuses pickled code (D171).
            checkpoint = torch.load(  # nosemgrep
                io.BytesIO(data), map_location="cpu", weights_only=True
            )
    except Exception as exc:  # any damaged or foreign file: refused the same way
        raise ModelUnavailableError(UnavailableReason.LOAD_FAILED, model) from exc
    if not isinstance(checkpoint, dict):
        raise ModelUnavailableError(UnavailableReason.LOAD_FAILED, model)
    return checkpoint


def _frozen(network: torch.nn.Module) -> torch.nn.Module:
    network.eval()
    for parameter in network.parameters():
        parameter.requires_grad_(False)
    return network


def load_segmentation(folder: Path | None, spec: Seg3dSpec = SEGMENTATION) -> Segmentation:
    """The nnU-Net ensemble from SEG3D_MODEL_DIR, every file checked."""
    if folder is None:
        raise ModelUnavailableError(UnavailableReason.NOT_CONFIGURED, spec.name)
    plans = _json(_read_checked(folder, spec.name, spec.plans, MAX_JSON_FILE_BYTES), spec.name)
    dataset = _json(_read_checked(folder, spec.name, spec.dataset, MAX_JSON_FILE_BYTES), spec.name)
    _read_checked(folder, spec.name, spec.fingerprint, MAX_JSON_FILE_BYTES)
    _check_dataset(dataset, spec.name)

    weights: list[dict[str, torch.Tensor]] = []
    mirroring: tuple[int, ...] | None = None
    for item in spec.folds:
        checkpoint = _checkpoint(
            _read_checked(folder, spec.name, item, MAX_MODEL_FILE_BYTES), spec.name
        )
        init_args = checkpoint.get("init_args")
        state = checkpoint.get("network_weights")
        axes = checkpoint.get("inference_allowed_mirroring_axes")
        if (
            checkpoint.get("trainer_name") != spec.trainer_name
            or checkpoint.get("current_epoch") != spec.epochs
            or not isinstance(init_args, dict)
            or init_args.get("configuration") != spec.configuration
            or init_args.get("plans") != plans
            or init_args.get("dataset_json") != dataset
            or not isinstance(state, dict)
            or not isinstance(axes, tuple)
            or (mirroring is not None and axes != mirroring)
        ):
            raise ModelUnavailableError(UnavailableReason.LOAD_FAILED, spec.name)
        mirroring = axes
        weights.append(state)

    try:
        plans_manager = PlansManager(plans)
        configuration = plans_manager.get_configuration(spec.configuration)
        network = nnUNetTrainer.build_network_architecture(
            plans_manager,
            configuration,
            determine_num_input_channels(plans_manager, configuration, dataset),
            plans_manager.get_label_manager(dataset).num_segmentation_heads,
            enable_deep_supervision=False,
        )
        for state in weights:  # every fold must fit the network exactly
            network.load_state_dict(state, strict=True)
        network.load_state_dict(weights[0], strict=True)
    except Exception as exc:
        raise ModelUnavailableError(UnavailableReason.LOAD_FAILED, spec.name) from exc
    if mirroring is None:  # a spec without folds
        raise ModelUnavailableError(UnavailableReason.LOAD_FAILED, spec.name)
    records = tuple(
        FileRecord(spec.name, spec.version, item.relative, item.sha256)
        for item in (spec.plans, spec.dataset, spec.fingerprint, *spec.folds)
    )
    return Segmentation(
        network=_frozen(network),
        fold_weights=tuple(weights),
        plans_manager=plans_manager,
        configuration_manager=configuration,
        dataset_json=dataset,
        trainer_name=spec.trainer_name,
        mirroring_axes=mirroring,
        files=records,
    )


@dataclass(frozen=True)
class BrainMask:
    """HD-BET: one network, one weight set (D239)."""

    network: torch.nn.Module
    weights: dict[str, torch.Tensor]
    plans_manager: PlansManager
    configuration_manager: ConfigurationManager
    dataset_json: dict[str, Any]
    trainer_name: str
    files: tuple[FileRecord, ...]


def load_brain_mask(folder: Path | None, spec: BrainMaskSpec = BRAIN_MASK) -> BrainMask | None:
    """HD-BET from HDBET_MODEL_DIR, every file checked. None when the setting is empty: raw scans
    then fail with "model not available", scans whose skull is already removed still run."""
    if folder is None:
        return None
    plans = _json(_read_checked(folder, spec.name, spec.plans, MAX_JSON_FILE_BYTES), spec.name)
    dataset = _json(_read_checked(folder, spec.name, spec.dataset, MAX_JSON_FILE_BYTES), spec.name)
    _read_checked(folder, spec.name, spec.fingerprint, MAX_JSON_FILE_BYTES)
    if dataset.get("labels") != {"background": 0, "brain": 1}:
        raise ModelUnavailableError(UnavailableReason.BAD_RESULTS_FILE, spec.name)
    checkpoint = _checkpoint(
        _read_checked(folder, spec.name, spec.weights, MAX_MODEL_FILE_BYTES), spec.name
    )
    init_args = checkpoint.get("init_args")
    weights = checkpoint.get("network_weights")
    if (
        checkpoint.get("trainer_name") != spec.trainer_name
        or checkpoint.get("current_epoch") != spec.epochs
        or not isinstance(init_args, dict)
        or init_args.get("configuration") != spec.configuration
        or not isinstance(weights, dict)
    ):
        raise ModelUnavailableError(UnavailableReason.LOAD_FAILED, spec.name)
    try:
        plans_manager = PlansManager(plans)
        configuration = plans_manager.get_configuration(spec.configuration)
        network = nnUNetTrainer.build_network_architecture(
            plans_manager,
            configuration,
            determine_num_input_channels(plans_manager, configuration, dataset),
            plans_manager.get_label_manager(dataset).num_segmentation_heads,
            enable_deep_supervision=False,
        )
        network.load_state_dict(weights, strict=True)
    except Exception as exc:
        raise ModelUnavailableError(UnavailableReason.LOAD_FAILED, spec.name) from exc
    return BrainMask(
        network=_frozen(network),
        weights=weights,
        plans_manager=plans_manager,
        configuration_manager=configuration,
        dataset_json=dataset,
        trainer_name=spec.trainer_name,
        files=tuple(
            FileRecord(spec.name, spec.version, item.relative, item.sha256)
            for item in (spec.plans, spec.dataset, spec.fingerprint, spec.weights)
        ),
    )


def _temperature(calibration: dict[str, Any], spec: Cls3dSpec) -> float:
    value = calibration.get("temperature")
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
        or abs(value - spec.temperature) > TEMPERATURE_TOLERANCE
    ):
        raise ModelUnavailableError(UnavailableReason.BAD_RESULTS_FILE, spec.name)
    return float(value)


def load_classifier(folder: Path | None, spec: Cls3dSpec = CLASSIFIER) -> Classifier:
    """The 3D tumor-type classifier from CLS3D_MODEL_DIR, every file checked."""
    if folder is None:
        raise ModelUnavailableError(UnavailableReason.NOT_CONFIGURED, spec.name)
    _json(_read_checked(folder, spec.name, spec.results, MAX_JSON_FILE_BYTES), spec.name)
    calibration = _json(
        _read_checked(folder, spec.name, spec.calibration, MAX_JSON_FILE_BYTES), spec.name
    )
    temperature = _temperature(calibration, spec)
    data = _read_checked(folder, spec.name, spec.weights, MAX_MODEL_FILE_BYTES)
    try:
        # Safe: the bytes passed their SHA-256 check; weights_only refuses pickled code (D153).
        state = torch.load(io.BytesIO(data), map_location="cpu", weights_only=True)  # nosemgrep
        if not isinstance(state, dict):
            raise TypeError("not a state_dict")
        network = DenseNet121(spatial_dims=3, in_channels=1, out_channels=len(CLASS_ORDER))
        network.load_state_dict(state, strict=True)
    except Exception as exc:
        raise ModelUnavailableError(UnavailableReason.LOAD_FAILED, spec.name) from exc
    records = tuple(
        FileRecord(spec.name, spec.version, item.relative, item.sha256)
        for item in (spec.weights, spec.results, spec.calibration)
    )
    return Classifier(network=_frozen(network), temperature=temperature, files=records)
