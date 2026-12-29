"""Can the 2D gatekeeper judge a 3D study? (D183: not with its own threshold. D249: with 0.5.)

Uses the app's own check (app/inference/real3d/gate.py): five middle axial T1C slices, at least 3
must pass. Every volume is scored once and judged with both thresholds.
- real: the six local cases (their skull is removed).
- altered: the same cases as a file could also come: axes in another order (a file without
  orientation), upside down, 5 mm slices from the side, cut tight to the head.
- made up: volumes that show no brain. They are synthetic. No real scan of another body part was
  tested, so this says nothing about, for example, a knee or an abdomen.

Writes numbers only, to results/gate_trial.csv. Run from backend/ (PowerShell), under a minute:
    uv run python ..\\ml\\evaluation\\seg3d\\gate_trial.py --cases D:\\testdata\\3d
"""

import argparse
import csv
from collections.abc import Iterator
from pathlib import Path

import numpy as np
from run_case import read  # also puts backend/ on the path

# isort: split
from app.core.config import get_settings
from app.inference.real3d.gate import (
    FRACTIONS,
    SLICES_NEEDED,
    THRESHOLD_3D,
    check_brain,
    load_gate_3d,
)
from scipy import ndimage

CASES = (
    "GLI_01666_000",
    "MEN_01431_000",
    "PIT_90",
    "GLI_00000_000",
    "MEN_00010_000",
    "PIT_101",
)
STRICT = 0.99755  # the 2D threshold, as read from gate_results.json
RESULTS = Path(__file__).parent / "results"
SHAPE = (160, 160, 120)


def altered(v: np.ndarray) -> Iterator[tuple[str, np.ndarray]]:
    yield "sagittal as axial", np.ascontiguousarray(v.transpose(1, 2, 0))
    yield "coronal as axial", np.ascontiguousarray(v.transpose(0, 2, 1))
    yield "upside down", np.ascontiguousarray(v[:, ::-1, ::-1])
    yield "5 voxel slices from the side", np.ascontiguousarray(v[::5])
    spots = np.argwhere(v != 0)
    low, high = spots.min(0), spots.max(0) + 1
    yield "cut tight", np.ascontiguousarray(v[tuple(map(slice, low, high))])


def made_up() -> Iterator[tuple[str, np.ndarray]]:
    rng = np.random.default_rng(0)
    x, y, z = np.meshgrid(*(np.linspace(-1, 1, n) for n in SHAPE), indexing="ij")

    def ball(cx: float, cy: float, rx: float, ry: float) -> np.ndarray:
        return ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 < 1

    noise = rng.normal(0, 1, SHAPE)
    yield "noise", 100 + 20 * noise
    yield "smooth noise", 100 + 400 * ndimage.gaussian_filter(noise, 6)
    yield "gradient", 100 * (x + 1.01)
    yield "box", 100.0 * (np.maximum(abs(x), abs(y)) < 0.6)
    yield "ball", 100.0 * (x**2 + y**2 + z**2 < 0.6)
    yield "bottle", 100.0 * ball(0, 0, 0.6, 0.6) + 5 * abs(noise)
    legs = 60.0 * (ball(-0.45, 0, 0.35, 0.4) | ball(0.45, 0, 0.35, 0.4))
    legs[ball(-0.45, 0, 0.12, 0.12) | ball(0.45, 0, 0.12, 0.12)] = 150
    yield "two legs", legs + 5 * abs(noise)
    trunk = 60.0 * ball(0, 0, 0.9, 0.6)
    for (cx, cy, rx, ry), value in {
        (-0.4, 0.1, 0.35, 0.3): 110,
        (0.5, 0.15, 0.2, 0.2): 140,
        (0, -0.35, 0.12, 0.12): 20,
        (0.1, 0.1, 0.07, 0.07): 200,
    }.items():
        trunk[ball(cx, cy, rx, ry)] = value
    yield "trunk", trunk + 5 * abs(noise)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=Path, required=True)
    args = ap.parse_args()
    gate = load_gate_3d(get_settings().gate2_model_dir)
    rows = []

    def judge(kind: str, name: str, volume: np.ndarray) -> None:
        accepted, numbers = check_brain(gate, volume.astype(np.float32))
        scores = numbers["scores"]
        strict = sum(s >= STRICT for s in scores)
        rows.append(
            {
                "kind": kind,
                "volume": name,
                **{f"slice_{round(f * 100)}": f"{s:.5f}" for f, s in zip(FRACTIONS, scores, strict=True)},
                f"passed_{STRICT}": strict,
                f"accepted_{STRICT}": strict >= SLICES_NEEDED,
                f"passed_{THRESHOLD_3D}": numbers["slices_passed"],
                f"accepted_{THRESHOLD_3D}": accepted,
            }
        )  # fmt: skip
        print(*rows[-1].values(), flush=True)

    volumes = {
        case: read(args.cases / case / f"{case}_0000.nii.gz")[0] for case in CASES
    }
    for case, volume in volumes.items():
        judge("real", case, volume)
    for case, volume in volumes.items():
        for change, other in altered(volume):
            judge("altered", f"{case}, {change}", other)
    for name, volume in made_up():
        judge("made up", name, volume)
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / "gate_trial.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
