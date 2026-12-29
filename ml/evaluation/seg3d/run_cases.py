"""The six local real cases through the app's real 3D analysis (M-3D step 5, D182).

For each case: both files cleaned as the parsing child does it (clean_study), analysed with the
checked real models as the 3D inference process does it (analyze_study, 4 threads), then compared
with the expert label. Writes numbers only (Dice, type, calibrated confidence, volumes, side,
regions, seconds) to results/six_cases.json and .csv beside this file; no image leaves the case
folder. A run with --only replaces those cases and keeps the others.

The classifier is also run once with the expert outline in place of nnU-Net's: its temperature was
fitted that way, while the app only has nnU-Net's outline (D180).

--zero-t2 replaces a real T2 by zeros, to see what a missing T2 costs where one exists (D181);
those results go to results/zero_t2.json.

Three cases are fold-0 validation cases: nnU-Net's fold 1 was trained on them, and the
classifier's epoch and temperature were chosen on fold 0, so their numbers are optimistic. Three
are locked test cases, seen by no model. Six cases are a check that the app runs the models right,
not a measurement of how good they are.

Run from backend/ (PowerShell), 3 to 14 minutes a case on the CPU:
    uv run python ..\\ml\\evaluation\\seg3d\\run_cases.py --cases D:\\testdata\\3d `
        [--only PIT_90] [--zero-t2]
"""

import argparse
import csv
import json
import time
from pathlib import Path

import numpy as np
import torch
from run_case import dice, read  # also puts backend/ on the path

# isort: split
from app.core.config import get_settings
from app.inference.real3d import predict
from app.inference.real3d.classifier_input import classifier_cube
from app.inference.real3d.loading import load_classifier, load_segmentation
from app.models import UploadFormat
from app.worker.parsing.clean import clean_study

CASES = (
    "GLI_01666_000",
    "MEN_01431_000",
    "PIT_90",
    "GLI_00000_000",
    "MEN_00010_000",
    "PIT_101",
)
RESULTS = Path(__file__).parent / "results"


def run(
    models: predict.Models, folder: Path, row: dict[str, str], zero_t2: bool
) -> dict[str, object]:
    case = row["case"]
    files = [(folder / case / f"{case}_000{k}.nii.gz").read_bytes() for k in (0, 1)]
    started = time.perf_counter()
    study = clean_study(
        (UploadFormat.NIFTI_GZ, files[0]), (UploadFormat.NIFTI_GZ, files[1])
    )
    cleaned = time.perf_counter()
    t2 = np.zeros_like(study.t2_voxels) if zero_t2 else study.t2_voxels
    result = predict.analyze_study(
        models, study.t1c.pixels, t2, study.affine, study.orientation_known,
        options=predict.Options("cpu", "on"),  # mirroring as in these results
    )  # fmt: skip
    done = time.perf_counter()
    label = np.rint(read(folder / case / f"{case}.nii.gz")[0]).astype(np.int16)
    if label.shape != result.labels.shape or not set(np.unique(label)) <= {0, 1, 2}:
        raise SystemExit(
            f"{case}: the label is not in the Dataset501 scheme on this grid"
        )
    zooms = tuple(float(z) for z in np.linalg.norm(study.affine[:3, :3], axis=0))
    expert = predict.classify(
        models.classifier,
        classifier_cube(study.t1c.pixels, label > 0, zooms),
        torch.device("cpu"),
    )
    finding, details = result.finding, result.details
    classifier = details["classifier"]
    return {
        "case": case,
        "set": "locked test"
        if row["split"] == "test"
        else f"validation (fold {row['fold']})",
        "t2_empty": not t2.any(),
        "true_type": row["tumor_type"],
        "predicted_type": finding.label.value if finding.label else None,
        "calibrated_confidence": finding.confidence,
        "probabilities": classifier["probabilities"] if classifier else None,
        "probabilities_expert_outline": dict(
            zip([c.value for c in predict.CLASS_ORDER], expert, strict=True)
        ),
        "dice_whole_tumor": round(dice(result.labels > 0, label > 0), 3),
        "dice_tumor_core": round(dice(result.labels == 1, label == 1), 3),
        "core_ml": details["volumes"]["tumor_core_ml"],
        "whole_ml": details["volumes"]["whole_tumor_ml"],
        "label_core_ml": float(row["core_ml"]),
        "label_whole_ml": round(float(row["core_ml"]) + float(row["edema_ml"]), 3),
        "side": finding.hemisphere.value if finding.hemisphere else None,
        "regions": [r.value for r in finding.regions],
        "location": details["location"],
        "pieces_removed": details["cleaning"]["pieces_removed"],
        "shape": list(label.shape),
        "setting": details["segmentation"]["setting"],
        "cleaning_seconds": round(cleaned - started, 1),
        "segmentation_seconds": details["segmentation"]["seconds"],
        "analysis_seconds": round(done - cleaned, 1),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=Path, required=True)
    ap.add_argument("--only", nargs="*", choices=CASES)
    ap.add_argument("--zero-t2", action="store_true")
    args = ap.parse_args()
    torch.set_num_threads(4)
    with (args.cases / "cases.csv").open(encoding="utf-8", newline="") as f:
        rows = {row["case"]: row for row in csv.DictReader(f) if row["case"] in CASES}
    settings = get_settings()
    models = predict.Models(
        load_segmentation(settings.seg3d_model_dir),
        load_classifier(settings.cls3d_model_dir),
    )
    RESULTS.mkdir(exist_ok=True)
    stored = RESULTS / ("zero_t2.json" if args.zero_t2 else "six_cases.json")
    done = (
        {r["case"]: r for r in json.loads(stored.read_text(encoding="utf-8"))}
        if stored.exists()
        else {}
    )
    for case in (
        args.only or CASES
    ):  # stored after every case, so a stopped run keeps them
        done[case] = run(models, args.cases, rows[case], args.zero_t2)
        print(json.dumps(done[case]), flush=True)
        results = [done[c] for c in CASES if c in done]
        stored.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    with stored.with_suffix(".csv").open("w", encoding="utf-8", newline="") as f:
        columns = [k for k, v in results[0].items() if not isinstance(v, dict | list)]
        writer = csv.DictWriter(f, columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(results)


if __name__ == "__main__":
    main()
