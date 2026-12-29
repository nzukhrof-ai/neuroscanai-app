"""One case through the app's real 3D analysis (M-3D step 3, D178): numbers only, nothing written.

Runs app/inference/real3d/predict.py analyze_study with the checked real models, as the 3D
inference process does, on one T1C + T2 pair, and prints the setting, time, volumes, side,
regions, classifier probabilities, and the largest whole-tumor probability. With --label, Dice of
the whole tumor and tumor core against it. With --no-mask-check, the classifier is also run on the
same cube WITHOUT the tumor-only masking (D176 point 2: one case only, not a measurement).

Run from backend/ (PowerShell):
    uv run python ..\\ml\\evaluation\\seg3d\\run_case.py --t1c <t1c.nii.gz> --t2 <t2.nii.gz> `
        [--label <seg.nii.gz> --scheme brats2023|dataset501] [--device cpu|cuda] `
        [--mirroring auto|on|off] [--no-mask-check]
"""

import argparse
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3] / "backend"
sys.path.insert(0, str(BACKEND))

import nibabel as nib
import numpy as np
import torch
from app.core.config import get_settings
from app.inference.real3d import classifier_input, predict
from app.inference.real3d.loading import (
    load_brain_mask,
    load_classifier,
    load_segmentation,
)
from scipy import ndimage


def read(path: Path) -> tuple[np.ndarray, np.ndarray]:
    # RAS, as the parsing child cleans it
    image = nib.as_closest_canonical(nib.load(path))
    return np.asarray(image.dataobj, dtype=np.float32), image.affine


def dice(a: np.ndarray, b: np.ndarray) -> float:
    total = a.sum() + b.sum()
    return float("nan") if total == 0 else float(2 * np.logical_and(a, b).sum() / total)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--t1c", type=Path, required=True)
    ap.add_argument("--t2", type=Path, required=True)
    ap.add_argument("--label", type=Path)
    ap.add_argument(
        "--scheme", choices=["brats2023", "dataset501"], default="brats2023"
    )
    ap.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    ap.add_argument("--mirroring", choices=["auto", "on", "off"], default="auto")
    ap.add_argument("--no-mask-check", action="store_true")
    args = ap.parse_args()
    torch.set_num_threads(4)
    settings = get_settings()
    t0 = time.perf_counter()
    models = predict.Models(
        load_segmentation(settings.seg3d_model_dir),
        load_classifier(settings.cls3d_model_dir),
        load_brain_mask(settings.hdbet_model_dir),
    )
    print(f"models checked and loaded in {time.perf_counter() - t0:.1f} s", flush=True)
    t1c, affine = read(args.t1c)
    t2, affine2 = read(args.t2)
    if t1c.shape != t2.shape or not np.allclose(affine, affine2, atol=1e-3):
        raise SystemExit("T1C and T2 are not on the same grid")
    channel = predict.whole_tumor_channel(models.segmentation)
    print(
        f"case: shape {t1c.shape}; whole-tumor probability channel {channel}",
        flush=True,
    )
    steps: list[tuple[str, float]] = []
    t0 = time.perf_counter()
    result = predict.analyze_study(
        models, t1c, t2, affine, True,
        progress=lambda s: steps.append((s, round(time.perf_counter() - t0, 1))),
        options=predict.Options(args.device, args.mirroring),
    )  # fmt: skip
    print(f"total {time.perf_counter() - t0:.1f} s; steps {steps}")
    finding, d = result.finding, result.details
    print(f"finding: {finding.model_dump(mode='json')}")
    for key in (
        "brain_mask",
        "segmentation",
        "cleaning",
        "volumes",
        "location",
        "classifier",
    ):
        print(f"{key}: {d.get(key)}")
    if args.label:
        label, _ = read(args.label)
        label = np.rint(label).astype(np.int16)
        core = np.isin(label, (1, 3)) if args.scheme == "brats2023" else label == 1
        print(f"Dice vs label: whole tumor {dice(result.labels > 0, label > 0):.3f}, "
              f"tumor core {dice(result.labels == 1, core):.3f}")  # fmt: skip
    if args.no_mask_check and result.labels.any():
        zooms = tuple(float(z) for z in np.linalg.norm(affine[:3, :3], axis=0))
        v, m = classifier_input.resampled(t1c, result.labels > 0, zooms)  # type: ignore[arg-type]
        brain = v > 0
        v = (v - v[brain].mean()) / (v[brain].std() + 1e-6) * brain
        c = np.round(np.argwhere(m > 0).mean(0)).astype(int) + 56
        v = np.pad(v, [(56, 56)] * 3)
        cube = (
            v[tuple(slice(ci - 56, ci + 56) for ci in c)]
            .astype(np.float16)
            .astype(np.float32)
        )
        cube = np.ascontiguousarray(cube[8:104, 8:104, 8:104])
        unmasked = predict.classify(models.classifier, cube, torch.device(args.device))
        masked = predict.classify(
            models.classifier,
            cube * ndimage.binary_dilation(np.pad(m > 0, 56)[
                tuple(slice(ci - 56, ci + 56) for ci in c)][8:104, 8:104, 8:104], iterations=5),
            torch.device(args.device),
        )  # fmt: skip
        print(f"classifier without masking: {[round(p, 4) for p in unmasked]}")
        print(f"classifier with masking (as the app): {[round(p, 4) for p in masked]}")


if __name__ == "__main__":
    main()
