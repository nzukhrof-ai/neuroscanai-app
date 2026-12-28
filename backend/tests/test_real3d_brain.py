"""The brain mask step for raw 3D scans (app/inference/real3d/brain.py, D239), with nnU-Net
replaced. Synthetic volumes only."""

from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import torch

from app.inference.real3d import brain, manifest
from app.inference.real3d.brain import BrainNotFoundError, find_brain, is_raw, with_margin

SHAPE = (150, 160, 140)
CPU = torch.device("cpu")


class _Network:
    def to(self, device: object) -> "_Network":
        return self


class _Model:
    network = _Network()
    weights = None
    plans_manager = configuration_manager = dataset_json = None
    trainer_name = "test"


def ball(radius: float, centre: tuple[int, int, int] = (75, 80, 70)) -> npt.NDArray[np.bool_]:
    grid = np.ogrid[tuple(slice(n) for n in SHAPE)]
    squared = sum((g - c) ** 2 for g, c in zip(grid, centre, strict=True))
    return np.asarray(squared <= radius**2)


@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """What the fake HD-BET returns, and what it was asked."""
    box: dict[str, Any] = {}

    class Predictor:
        def __init__(self, **options: Any) -> None:
            box["options"] = options

        def manual_initialization(self, *arguments: Any) -> None:
            box["axes"] = arguments[-1]

        def predict_single_npy_array(self, data: Any, properties: Any) -> Any:
            box["data"], box["spacing"] = data, properties["spacing"]
            return box["mask"].transpose(2, 1, 0).astype(np.uint8)

    monkeypatch.setattr(brain, "nnUNetPredictor", Predictor)
    return box


def test_a_scan_with_its_skull_is_raw_and_a_stripped_one_is_not() -> None:
    noise = np.full(SHAPE, 3.0, dtype=np.float32)  # 3.4 L of anything but 0
    assert is_raw(noise, 0.001)
    assert not is_raw(noise * ball(70), 0.001)  # a brain of 1.4 L on 0
    assert not is_raw(noise * ball(35), 0.008)  # the same with 2 mm voxels


def test_the_margin_is_measured_in_mm() -> None:
    dot = np.zeros((41, 41, 41), dtype=bool)
    dot[20, 20, 20] = True
    grown = with_margin(dot, (1.0, 2.0, 4.0), 8.0)
    assert np.flatnonzero(grown[:, 20, 20]).tolist() == list(range(12, 29))
    assert np.flatnonzero(grown[20, :, 20]).tolist() == list(range(16, 25))
    assert np.flatnonzero(grown[20, 20, :]).tolist() == list(range(18, 23))
    assert manifest.BRAIN_MARGIN_MM == 26.0  # as the training data was prepared


def test_the_largest_piece_is_the_brain(answer: dict[str, Any]) -> None:
    answer["mask"] = ball(60) | ball(5, (10, 10, 10))
    t1c = np.random.default_rng(0).random(SHAPE, dtype=np.float32)
    found = find_brain(_Model(), t1c, (1.0, 1.0, 1.0), CPU, ())  # type: ignore[arg-type]
    np.testing.assert_array_equal(found, ball(60))
    assert answer["data"].shape == (1, *SHAPE[::-1])  # one channel, in nnU-Net's order
    np.testing.assert_array_equal(answer["data"][0].transpose(2, 1, 0), t1c)
    assert answer["axes"] is None and answer["options"]["use_mirroring"] is False


@pytest.mark.parametrize("radius", [0, 20, 82])  # nothing, 0.03 L, 2.3 L
def test_an_implausible_brain_is_an_error_not_a_guess(
    answer: dict[str, Any], radius: float
) -> None:
    answer["mask"] = ball(radius) if radius else np.zeros(SHAPE, dtype=bool)
    with pytest.raises(BrainNotFoundError, match="mL"):
        find_brain(
            _Model(),  # type: ignore[arg-type]
            np.ones(SHAPE, dtype=np.float32),
            (1.0, 1.0, 1.0),
            CPU,
            (),
        )
