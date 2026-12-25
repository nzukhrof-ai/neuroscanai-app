"""A few real 2D images through the app's real 2D analysis (M-2D, D189): does the app run the models as
intended? A functional check on 8 images and 3 skull-stripped slices, NOT an evaluation: it says
nothing about how often the models are right.

- The images of cases.csv (two per class, from BRISC's test split), cleaned as the parsing child does
  it (clean_upload), then analysed as the inference process does it (analyze_picture, 4 threads).
- Three axial slices, at half the brain's height, of the skull-stripped volumes of the 3D check (BraTS
  GLI and MEN; the PIT volumes still show skin and skull, D182), written as one-slice NIfTI files and
  cleaned the same way.

Writes numbers only to results/cases.csv and .json beside this file; no image leaves its folder.
Run from backend/ (PowerShell), about a minute on the CPU:
    uv run python ..\\ml\\evaluation\\seg2d\\run_cases.py --images D:\\testdata\\2d --volumes D:\\testdata\\3d
"""

import argparse
import csv
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))

import nibabel as nib
import numpy as np
import torch
from app.core.config import get_settings
from app.inference.contract import build_facts_card
from app.inference.real2d.loading import ModelPaths, load_models
from app.inference.real2d.predict import analyze_picture
from app.inference.real2d.slices import model_slice
from app.models import InputType, UploadFormat
from app.worker.parsing.clean import ImageFormat, clean_upload

VOLUMES = ("GLI_00000_000", "GLI_01666_000", "MEN_00010_000")
RESULTS = Path(__file__).parent / "results"


def middle_slice(folder: Path, case: str) -> bytes:
    """The T1C's axial slice halfway up the brain, as a one-slice NIfTI file."""
    source = nib.load(folder / case / f"{case}_0000.nii.gz")
    volume = nib.as_closest_canonical(source)
    voxels = np.asarray(volume.dataobj, dtype=np.float32)
    filled = np.flatnonzero((voxels > 0).any(axis=(0, 1)))
    z = round((int(filled[0]) + int(filled[-1])) / 2)
    return nib.Nifti1Image(voxels[:, :, z : z + 1], volume.affine).to_bytes()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", type=Path, required=True)
    ap.add_argument("--volumes", type=Path, required=True)
    args = ap.parse_args()
    torch.set_num_threads(4)
    settings = get_settings()
    models = load_models(
        ModelPaths(
            settings.gate2_model_dir,
            settings.cls4_model_dir,
            settings.seg2d_model_path,
            settings.cls2d_crop_model_dir,
        )
    )
    with (args.images / "cases.csv").open(encoding="utf-8", newline="") as f:
        cases = [
            (
                r["file"],
                r["true_class"],
                UploadFormat.JPEG,
                (args.images / r["file"]).read_bytes(),
            )
            for r in csv.DictReader(f)
        ]
    cases += [
        (f"{c}, axial slice", "glioma" if c.startswith("GLI") else "meningioma",
         UploadFormat.NIFTI, middle_slice(args.volumes, c))
        for c in VOLUMES
    ]  # fmt: skip

    rows, full = [], []
    for name, true_class, upload_format, data in cases:
        cleaned = clean_upload(upload_format, data)
        picture = model_slice(
            cleaned.analysis_input,
            from_volume=cleaned.image_format is not ImageFormat.PNG,
        )
        started = time.perf_counter()
        result = analyze_picture(models, picture)
        seconds = round(time.perf_counter() - started, 1)
        details = {k: v for k, v in result.details.items() if k != "files"}
        presence, outline = details["presence"], details["outline"]
        kind = None
        if result.finding is not None:
            kind = build_facts_card(
                InputType.IMAGE_2D,
                result.finding,
                mask_id=None,
                uncertain_threshold=settings.uncertain_threshold,
                orientation_missing=cleaned.orientation_missing,
            ).tumor_type
        rows.append(
            {
                "file": name,
                "true_class": true_class,
                "gate_score": round(details["gate"]["probability"], 5),
                "cls4_tumor_probability": presence
                and round(presence["tumor_probability"], 4),
                "outline_area_percent": outline and round(outline["area_percent"], 3),
                "largest_piece_percent": outline
                and round(outline["largest_piece_percent"], 3),
                "type": kind and kind.label.value,
                "confidence": kind and kind.confidence and round(kind.confidence, 4),
                "uncertain": kind and kind.uncertain,
                "presence": presence and presence["result"],
                "guard": details["skull_check"]["skull_stripped"],
                "refused": result.refusal.value
                if result.refusal
                else ("not_brain_mri" if kind is None else None),
                "seconds": seconds,
            }
        )
        full.append({"file": name, "true_class": true_class, **details})
        print(json.dumps(rows[-1]), flush=True)

    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / "cases.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (RESULTS / "cases.json").write_text(
        json.dumps(full, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
