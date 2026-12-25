"""Can the 2D gatekeeper also judge a 3D study? (M-3D step 5, D171 answer 4, D183)

Five middle axial T1C slices of each local case, at 40, 45, 50, 55 and 60 % of the brain's extent
from bottom to top (fixed before the first run), made into a picture exactly as the app does for a
single DICOM slice (slices.model_slice) and scored by the app's checked gatekeeper with its own
threshold. A case is accepted when at least 3 of its 5 slices are. The rule agreed beforehand: if a
real BraTS case is refused, there is no image gate for 3D.

Writes numbers only, to results/gate_trial.csv. Run from backend/ (PowerShell), under a minute:
    uv run python ..\\ml\\evaluation\\seg3d\\gate_trial.py --cases D:\\testdata\\3d
"""

import argparse
import csv
from pathlib import Path

import numpy as np
from run_case import read  # also puts backend/ on the path

# isort: split
from app.core.config import get_settings
from app.inference.analyzer import AnalysisInput
from app.inference.real2d.loading import ModelPaths, load_models
from app.inference.real2d.predict import gate_probability
from app.inference.real2d.preprocess import gate_input
from app.inference.real2d.slices import model_slice
from app.models import InputType

CASES = (
    "GLI_01666_000",
    "MEN_01431_000",
    "PIT_90",
    "GLI_00000_000",
    "MEN_00010_000",
    "PIT_101",
)
FRACTIONS = (0.40, 0.45, 0.50, 0.55, 0.60)
RESULTS = Path(__file__).parent / "results"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=Path, required=True)
    args = ap.parse_args()
    settings = get_settings()
    models = load_models(
        ModelPaths(
            settings.gate2_model_dir,
            settings.cls4_model_dir,
            settings.seg2d_model_path,
            settings.cls2d_crop_model_dir,
        )
    )
    rows = []
    for case in CASES:
        t1c, _ = read(args.cases / case / f"{case}_0000.nii.gz")
        filled = np.flatnonzero((t1c > 0).any(axis=(0, 1)))
        low, high = int(filled[0]), int(filled[-1])
        scores = []
        for fraction in FRACTIONS:
            z = round(low + fraction * (high - low))
            one = AnalysisInput(InputType.IMAGE_2D, t1c[:, :, z : z + 1], None)
            picture = model_slice(one, from_volume=True)
            scores.append(gate_probability(models.gate, gate_input(picture)))
        passed = sum(s >= models.gate_threshold for s in scores)
        rows.append(
            {
                "case": case,
                **{f"slice_{round(f * 100)}": f"{s:.5f}" for f, s in zip(FRACTIONS, scores, strict=True)},
                "slices_accepted": passed,
                "case_accepted": passed >= 3,
                "threshold": f"{models.gate_threshold:.5f}",
            }
        )  # fmt: skip
        print(rows[-1], flush=True)
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / "gate_trial.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
