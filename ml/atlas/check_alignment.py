"""Check that one real BraTS case lines up with the region map (D139). Run by hand; never in CI.

Reads BRATS_DIR (environment, or the repo's .env). Picks one case folder, turns its T1 image to
RAS+ from its own header (as mask_facts does), and compares its brain (voxels above 0) with the
atlas brain: Dice as read, and with front/back or up/down flipped. As read should clearly win.
Left/right cannot be checked this way, because a brain's outline is nearly symmetric; it rests on
the header, which the unit tests cover. Prints numbers only: no file names, no patient or case
identifiers.

Run from the repository root:
    uv run --project backend python ml/atlas/check_alignment.py [--case N]
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
import numpy.typing as npt

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

from app.cgvm.atlas import REGION_CODES, load_atlas
from app.cgvm.orientation import axcodes, has_orientation, spacing_mm, to_ras
from app.inference.contract import Region


def brats_dir() -> Path | None:
    value = os.environ.get("BRATS_DIR", "")
    env = REPO / ".env"
    if not value and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("BRATS_DIR="):
                value = line.split("=", 1)[1].strip().strip('"')
    return Path(value) if value else None


def find_files(case: Path) -> tuple[Path, Path | None]:
    files = sorted(case.glob("*.nii*"))
    image = next(
        (f for f in files if "t1" in f.name.lower() and "seg" not in f.name.lower()),
        None,
    )
    image = image or next((f for f in files if "seg" not in f.name.lower()), None)
    if image is None:
        raise SystemExit("no image file in the case folder")
    seg = next((f for f in files if "seg" in f.name.lower()), None)
    return image, seg


def dice(a: npt.NDArray[np.bool_], b: npt.NDArray[np.bool_]) -> float:
    return float(2 * np.sum(a & b) / (np.sum(a) + np.sum(b)))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--case", type=int, default=1, help="which case folder, counted from 1 (sorted)"
    )
    args = parser.parse_args()
    root = brats_dir()
    if root is None or not root.is_dir():
        print("Set BRATS_DIR in .env to the folder that holds the BraTS case folders.")
        return 1
    cases = sorted(p for p in root.iterdir() if p.is_dir())
    if not 1 <= args.case <= len(cases):
        print(f"--case must be between 1 and {len(cases)}")
        return 1
    image_path, seg_path = find_files(cases[args.case - 1])
    image = nib.load(image_path)
    print(f"case {args.case} of {len(cases)}")
    print(
        f"  header: axes {axcodes(image.affine)}, orientation recorded: {has_orientation(image.header)}, "
        f"shape {image.shape}, voxel {tuple(round(s, 3) for s in spacing_mm(image.affine))} mm"
    )

    data, _ = to_ras(np.asarray(image.dataobj), image.affine)
    atlas = load_atlas()
    if data.shape != atlas.shape:
        print(
            f"  shape after turning to RAS+ is {data.shape}, not the atlas grid {atlas.shape}: not aligned"
        )
        return 1
    brain = data > 0
    atlas_brain = (atlas.labels > 0) & (
        (atlas.labels // 10) != REGION_CODES[Region.SELLAR_REGION]
    )
    results = {
        "as read": dice(brain, atlas_brain),
        "front/back flipped": dice(np.flip(brain, axis=1), atlas_brain),
        "up/down flipped": dice(np.flip(brain, axis=2), atlas_brain),
        "left/right flipped (not decisive)": dice(np.flip(brain, axis=0), atlas_brain),
    }
    for name, value in results.items():
        print(f"  Dice {name:<34} {value:.3f}")
    best = max(
        ("as read", "front/back flipped", "up/down flipped"), key=lambda k: results[k]
    )
    print(
        f"  best: {best}"
        + ("" if best == "as read" else "  <-- the grid does not match as read")
    )

    if seg_path is not None:
        seg = np.asarray(nib.load(seg_path).dataobj)
        values = sorted(int(v) for v in np.unique(seg) if v != 0)
        guess = (
            "brats2021" if 4 in values else "brats2023" if 3 in values else "unclear"
        )
        print(f"  segmentation labels {values}: scheme {guess}")
    return 0 if best == "as read" else 2


if __name__ == "__main__":
    sys.exit(main())
