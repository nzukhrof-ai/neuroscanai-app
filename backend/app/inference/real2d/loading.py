"""Loading the real 2D models once, refusing anything that is not exactly the known files (D153).

For every file: it must exist, its SHA-256 must be the one in the manifest, and the weights must
load with `torch.load(weights_only=True)` (tensors only, no code is run) into the named architecture
(timm; the outline model: segmentation_models_pytorch's U-Net, D185) with every key matching. The
gatekeeper's threshold and the temperatures come from the training runs' results files.
Any failure raises ModelUnavailableError with a fixed reason; there is no fallback.
"""

import hashlib
import io
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import segmentation_models_pytorch as smp
import timm
import torch

from app.inference.real2d.manifest import (
    CLASSIFIER,
    CROP_CLASSIFIER,
    EXPECTED_CROP_TEMPERATURE,
    EXPECTED_GATE_THRESHOLD,
    EXPECTED_TEMPERATURE,
    GATE,
    READ_VALUE_TOLERANCE,
    SEGMENTER,
    ModelFile,
    ModelSpec,
)

MAX_MODEL_FILE_BYTES = 512 * 1024 * 1024
MAX_RESULTS_FILE_BYTES = 64 * 1024


class UnavailableReason(StrEnum):
    NOT_CONFIGURED = "not_configured"  # the setting naming the folder is empty
    FILE_MISSING = "file_missing"
    CHECKSUM_MISMATCH = "checksum_mismatch"
    DEVICE_UNAVAILABLE = "device_unavailable"  # INFERENCE_DEVICE=cuda without a usable GPU
    LOAD_FAILED = "load_failed"
    BAD_RESULTS_FILE = "bad_results_file"


class ModelUnavailableError(Exception):
    def __init__(self, reason: UnavailableReason, model: str) -> None:
        super().__init__(f"{model}: {reason.value}")
        self.reason = reason
        self.model = model


@dataclass(frozen=True)
class FileRecord:
    """Stored with every result: which file, exactly, made it."""

    model: str
    version: str
    file: str
    sha256: str

    def as_json(self) -> dict[str, str]:
        return {
            "model": self.model,
            "version": self.version,
            "file": self.file,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class Expected:
    """What the results files must say (manifest values; tests use their own)."""

    gate_threshold: float = EXPECTED_GATE_THRESHOLD
    temperature: float = EXPECTED_TEMPERATURE
    crop_temperature: float = EXPECTED_CROP_TEMPERATURE
    tolerance: float = READ_VALUE_TOLERANCE


@dataclass(frozen=True)
class LoadedModels:
    gate: torch.nn.Module
    gate_threshold: float
    classifiers: tuple[torch.nn.Module, ...]  # cls4: tumor or not
    temperature: float
    segmenter: torch.nn.Module  # the outline
    crop_classifiers: tuple[torch.nn.Module, ...]  # the type
    crop_temperature: float
    files: tuple[FileRecord, ...]


@dataclass(frozen=True)
class ModelPaths:
    """Where the models are (settings); None is an empty setting."""

    gate_dir: Path | None  # GATE2_MODEL_DIR
    classifier_dir: Path | None  # CLS4_MODEL_DIR
    segmenter_file: Path | None  # SEG2D_MODEL_PATH
    crop_dir: Path | None  # CLS2D_CROP_MODEL_DIR


@dataclass(frozen=True)
class ModelSpecs:
    """The manifest's models; tests give their own small files."""

    gate: ModelSpec = GATE
    classifier: ModelSpec = CLASSIFIER
    segmenter: ModelSpec = SEGMENTER
    crop: ModelSpec = CROP_CLASSIFIER


def _read_checked(folder: Path, spec: ModelSpec, item: ModelFile, max_bytes: int) -> bytes:
    return _read_file(folder / item.relative, spec, item, max_bytes)


def _read_file(path: Path, spec: ModelSpec, item: ModelFile, max_bytes: int) -> bytes:
    try:
        if not path.is_file() or path.stat().st_size > max_bytes:
            raise ModelUnavailableError(UnavailableReason.FILE_MISSING, spec.name)
        data = path.read_bytes()
    except OSError as exc:
        raise ModelUnavailableError(UnavailableReason.FILE_MISSING, spec.name) from exc
    if hashlib.sha256(data).hexdigest() != item.sha256:
        raise ModelUnavailableError(UnavailableReason.CHECKSUM_MISMATCH, spec.name)
    return data


def _timm_model(spec: ModelSpec) -> torch.nn.Module:
    model: torch.nn.Module = timm.create_model(
        spec.architecture, pretrained=False, num_classes=spec.num_classes
    )
    return model


def _unet(spec: ModelSpec) -> torch.nn.Module:
    # encoder_weights=None: nothing is downloaded; every weight comes from the checked file.
    model: torch.nn.Module = smp.Unet(
        spec.architecture, encoder_weights=None, in_channels=3, classes=spec.num_classes
    )
    return model


def _network(
    spec: ModelSpec, data: bytes, build: Callable[[ModelSpec], torch.nn.Module] = _timm_model
) -> torch.nn.Module:
    try:
        # Safe: the bytes passed their SHA-256 check; weights_only refuses pickled code (D153).
        state = torch.load(io.BytesIO(data), map_location="cpu", weights_only=True)  # nosemgrep
        if not isinstance(state, dict):
            raise TypeError("not a state_dict")
        model = build(spec)
        model.load_state_dict(state, strict=True)
    except Exception as exc:  # any damaged or foreign file: refused the same way
        raise ModelUnavailableError(UnavailableReason.LOAD_FAILED, spec.name) from exc
    model.eval()
    for parameter in model.parameters():
        parameter.requires_grad_(False)
    return model


def _read_value(data: bytes, key: str, expected: float, tolerance: float, spec: ModelSpec) -> float:
    try:
        parsed: Any = json.loads(data)
        value = parsed[key]
    except (ValueError, KeyError, TypeError) as exc:
        raise ModelUnavailableError(UnavailableReason.BAD_RESULTS_FILE, spec.name) from exc
    if (
        not isinstance(value, float)
        or not math.isfinite(value)
        or abs(value - expected) > tolerance
    ):
        raise ModelUnavailableError(UnavailableReason.BAD_RESULTS_FILE, spec.name)
    return value


def _records(spec: ModelSpec) -> list[FileRecord]:
    results = () if spec.results is None else (spec.results,)
    return [
        FileRecord(spec.name, spec.version, item.relative, item.sha256)
        for item in (*spec.weights, *results)
    ]


def _results_value(
    folder: Path, spec: ModelSpec, name: str, expected: float, tolerance: float
) -> float:
    if spec.results is None:
        raise ModelUnavailableError(UnavailableReason.BAD_RESULTS_FILE, spec.name)
    data = _read_checked(folder, spec, spec.results, MAX_RESULTS_FILE_BYTES)
    return _read_value(data, name, expected, tolerance, spec)


def _folds(folder: Path, spec: ModelSpec) -> tuple[torch.nn.Module, ...]:
    return tuple(
        _network(spec, _read_checked(folder, spec, item, MAX_MODEL_FILE_BYTES))
        for item in spec.weights
    )


def load_gate(
    folder: Path | None, spec: ModelSpec = GATE
) -> tuple[torch.nn.Module, tuple[FileRecord, ...]]:
    """Only the gatekeeper, for 3D studies (D249). Its own threshold is not used there."""
    if folder is None:
        raise ModelUnavailableError(UnavailableReason.NOT_CONFIGURED, spec.name)
    (weights,) = spec.weights
    network = _network(spec, _read_checked(folder, spec, weights, MAX_MODEL_FILE_BYTES))
    return network, tuple(r for r in _records(spec) if r.file == weights.relative)


def load_models(
    paths: ModelPaths, *, specs: ModelSpecs | None = None, expected: Expected | None = None
) -> LoadedModels:
    """Load all four models. 2D analysis needs every one of them (D185)."""
    specs, expected = specs or ModelSpecs(), expected or Expected()
    gate_dir, classifier_dir = paths.gate_dir, paths.classifier_dir
    segmenter_file, crop_dir = paths.segmenter_file, paths.crop_dir
    if gate_dir is None:
        raise ModelUnavailableError(UnavailableReason.NOT_CONFIGURED, specs.gate.name)
    if classifier_dir is None:
        raise ModelUnavailableError(UnavailableReason.NOT_CONFIGURED, specs.classifier.name)
    if segmenter_file is None:
        raise ModelUnavailableError(UnavailableReason.NOT_CONFIGURED, specs.segmenter.name)
    if crop_dir is None:
        raise ModelUnavailableError(UnavailableReason.NOT_CONFIGURED, specs.crop.name)

    # The small results files first: a wrong one is found before gigabytes are read.
    tolerance = expected.tolerance
    threshold = _results_value(
        gate_dir, specs.gate, "threshold", expected.gate_threshold, tolerance
    )
    temperature = _results_value(
        classifier_dir, specs.classifier, "T", expected.temperature, tolerance
    )
    crop_temperature = _results_value(
        crop_dir, specs.crop, "temperature", expected.crop_temperature, tolerance
    )
    (gate_weights,) = specs.gate.weights
    (segmenter_weights,) = specs.segmenter.weights
    return LoadedModels(
        gate=_network(
            specs.gate, _read_checked(gate_dir, specs.gate, gate_weights, MAX_MODEL_FILE_BYTES)
        ),
        gate_threshold=threshold,
        classifiers=_folds(classifier_dir, specs.classifier),
        temperature=temperature,
        segmenter=_network(
            specs.segmenter,
            _read_file(segmenter_file, specs.segmenter, segmenter_weights, MAX_MODEL_FILE_BYTES),
            _unet,
        ),
        crop_classifiers=_folds(crop_dir, specs.crop),
        crop_temperature=crop_temperature,
        files=tuple(
            record
            for spec in (specs.gate, specs.classifier, specs.segmenter, specs.crop)
            for record in _records(spec)
        ),
    )
