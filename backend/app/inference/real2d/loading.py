"""Loading the real 2D models once, refusing anything that is not exactly the known files (D153).

For every file: it must exist, its SHA-256 must be the one in the manifest, and the weights must
load with `torch.load(weights_only=True)` (tensors only, no code is run) into the named timm
architecture with every key matching. The thresholds come from the training run's results file.
Any failure raises ModelUnavailableError with a fixed reason; there is no fallback.
"""

import hashlib
import io
import json
import math
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import timm
import torch

from app.inference.real2d.manifest import (
    CLASSIFIER,
    EXPECTED_GATE_THRESHOLD,
    EXPECTED_TEMPERATURE,
    GATE,
    READ_VALUE_TOLERANCE,
    ModelFile,
    ModelSpec,
)

MAX_MODEL_FILE_BYTES = 512 * 1024 * 1024
MAX_RESULTS_FILE_BYTES = 64 * 1024


class UnavailableReason(StrEnum):
    NOT_CONFIGURED = "not_configured"  # the setting naming the folder is empty
    FILE_MISSING = "file_missing"
    CHECKSUM_MISMATCH = "checksum_mismatch"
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
    tolerance: float = READ_VALUE_TOLERANCE


@dataclass(frozen=True)
class LoadedModels:
    gate: torch.nn.Module
    gate_threshold: float
    classifiers: tuple[torch.nn.Module, ...]
    temperature: float
    files: tuple[FileRecord, ...]


def _read_checked(folder: Path, spec: ModelSpec, item: ModelFile, max_bytes: int) -> bytes:
    path = folder / item.relative
    try:
        if not path.is_file() or path.stat().st_size > max_bytes:
            raise ModelUnavailableError(UnavailableReason.FILE_MISSING, spec.name)
        data = path.read_bytes()
    except OSError as exc:
        raise ModelUnavailableError(UnavailableReason.FILE_MISSING, spec.name) from exc
    if hashlib.sha256(data).hexdigest() != item.sha256:
        raise ModelUnavailableError(UnavailableReason.CHECKSUM_MISMATCH, spec.name)
    return data


def _network(spec: ModelSpec, data: bytes) -> torch.nn.Module:
    try:
        # Safe: the bytes passed their SHA-256 check; weights_only refuses pickled code (D153).
        state = torch.load(io.BytesIO(data), map_location="cpu", weights_only=True)  # nosemgrep
        if not isinstance(state, dict):
            raise TypeError("not a state_dict")
        model = timm.create_model(spec.architecture, pretrained=False, num_classes=spec.num_classes)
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
    return [
        FileRecord(spec.name, spec.version, item.relative, item.sha256)
        for item in (*spec.weights, spec.results)
    ]


def load_models(
    gate_dir: Path | None,
    classifier_dir: Path | None,
    *,
    gate_spec: ModelSpec = GATE,
    classifier_spec: ModelSpec = CLASSIFIER,
    expected: Expected | None = None,
) -> LoadedModels:
    """Load both models from their folders (settings GATE2_MODEL_DIR and CLS4_MODEL_DIR)."""
    expected = expected or Expected()
    if gate_dir is None:
        raise ModelUnavailableError(UnavailableReason.NOT_CONFIGURED, gate_spec.name)
    if classifier_dir is None:
        raise ModelUnavailableError(UnavailableReason.NOT_CONFIGURED, classifier_spec.name)

    gate_results = _read_checked(gate_dir, gate_spec, gate_spec.results, MAX_RESULTS_FILE_BYTES)
    threshold = _read_value(
        gate_results, "threshold", expected.gate_threshold, expected.tolerance, gate_spec
    )
    (gate_weights,) = gate_spec.weights
    gate = _network(
        gate_spec, _read_checked(gate_dir, gate_spec, gate_weights, MAX_MODEL_FILE_BYTES)
    )

    cls_results = _read_checked(
        classifier_dir, classifier_spec, classifier_spec.results, MAX_RESULTS_FILE_BYTES
    )
    temperature = _read_value(
        cls_results, "T", expected.temperature, expected.tolerance, classifier_spec
    )
    classifiers = tuple(
        _network(
            classifier_spec,
            _read_checked(classifier_dir, classifier_spec, item, MAX_MODEL_FILE_BYTES),
        )
        for item in classifier_spec.weights
    )
    return LoadedModels(
        gate=gate,
        gate_threshold=threshold,
        classifiers=classifiers,
        temperature=temperature,
        files=(*_records(gate_spec), *_records(classifier_spec)),
    )
