"""How well the app finds the sella and the middle of the head (D242). Numbers only.

Three measurements, all with the app's own code (app/cgvm):

  cases   side and regions of each case as before D242 (the whole brain's alignment) and now.
  moved   the same scan, turned and shifted by known amounts, goes through everything again. The
          answer should move with the scan; how far it does not is the error printed. This shows
          whether the method is stable. It does NOT show whether it finds the true sella.
  known   BraTS scans are stored where they lie on the atlas. How far each alignment puts the
          sellar region from there. Those scans have no skull, and the stored place is an
          alignment itself, so this is a comparison with a reference, not with the truth.

Cases: every *_0000.nii.gz under --scans (T1C), its outline from the expert under --labels
(<case>.nii.gz; default: the same folder tree). A folder with a cases.csv can be limited to the test
split with --cases. Scans with a skull need HD-BET (--hdbet), or its masks under --brains.

Run from backend/ (PowerShell):
    uv run python ..\\ml\\evaluation\\location\\pituitary_location.py cases --scans D:\\testdata\\3d `
        --only PIT --hdbet D:\\models\\hdbet --brains D:\\testdata\\brains --out results.csv
"""

import argparse
import csv
import sys
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[3] / "backend"
sys.path.insert(0, str(BACKEND))

import nibabel as nib
import numpy as np
from app.cgvm import registration, sella
from app.cgvm.atlas import load_atlas
from app.cgvm.mask_facts import Involvement, MaskFacts, Scheme, mask_facts
from app.cgvm.placement import Placement, placed_facts
from app.inference.contract import Hemisphere, Region
from scipy import ndimage

SKULL_REMOVED_MAX_ML = 2200.0  # as app/inference/real3d/brain.py
# (turn about left-right, front-back, up-down in degrees; shift in mm)
MOVES = [
    ((12, 0, 0), (0, 6, -8)),
    ((-8, 6, 5), (7, -5, 4)),
    ((5, -7, -10), (-6, 9, 6)),
]
Array = np.ndarray


@dataclass
class Case:
    name: str
    t1c: Array
    outline: Array  # Dataset501 labels: 1 tumor core, 2 edema
    affine: Array
    brain: Array

    @property
    def spacing(self) -> tuple[float, float, float]:
        x, y, z = (float(v) for v in np.linalg.norm(self.affine[:3, :3], axis=0))
        return (x, y, z)


def read(path: Path) -> tuple[Array, Array]:
    image = nib.as_closest_canonical(nib.load(path))
    return np.asarray(image.dataobj), np.asarray(image.affine, dtype=float)


def split_of(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        return {row["case"]: row["split"] for row in csv.DictReader(file)}


class Brains:
    """The brain without a margin: from --brains when it is there, else HD-BET (then kept there)."""

    def __init__(
        self, folder: Path | None, model_dir: Path | None, device: str
    ) -> None:
        self.folder, self.model_dir, self.device = folder, model_dir, device
        self.model: Any = None

    def of(self, name: str, t1c: Array, affine: Array, spacing: Any) -> Array:
        if np.count_nonzero(t1c) * np.prod(spacing) / 1000 <= SKULL_REMOVED_MAX_ML:
            return t1c != 0
        stored = self.folder / f"{name}_brain.nii.gz" if self.folder else None
        if stored is not None and stored.exists():
            return read(stored)[0] > 0
        if self.model_dir is None:
            raise SystemExit(f"{name} has a skull: give --hdbet or --brains")
        import torch
        from app.inference.real3d.brain import find_brain
        from app.inference.real3d.loading import load_brain_mask

        torch.set_num_threads(4)
        if self.model is None:
            self.model = load_brain_mask(self.model_dir)
        axes = (0, 1, 2) if self.device == "cuda" else ()
        brain = find_brain(self.model, t1c, spacing, torch.device(self.device), axes)
        if stored is not None:
            stored.parent.mkdir(parents=True, exist_ok=True)
            nib.save(nib.Nifti1Image(brain.astype(np.uint8), affine), stored)
        return brain


def cases(args: argparse.Namespace) -> Iterator[Case]:
    split = split_of(args.cases)
    brains = Brains(args.brains, args.hdbet, args.device)
    labels = args.labels or args.scans
    done = 0
    for path in sorted(args.scans.rglob("*_0000.nii.gz")):
        name = path.name.removesuffix("_0000.nii.gz")
        if args.only and not any(name.startswith(o) for o in args.only):
            continue
        if split and split.get(name) != "test":
            continue
        outlines = [
            p for p in labels.rglob(f"{name}.nii.gz") if "brain" not in p.parent.name
        ]
        if not outlines:
            print(f"{name}: no outline, left out", flush=True)
            continue
        t1c, affine = read(path)
        outline, other = read(outlines[0])
        if outline.shape != t1c.shape or not np.allclose(affine, other, atol=1e-2):
            print(f"{name}: scan and outline are not on one grid, left out", flush=True)
            continue
        found = np.rint(outline).astype(np.uint8)
        found[found == 3] = 1  # BraTS 2023: enhancing tumor belongs to the core
        x, y, z = (float(v) for v in np.linalg.norm(affine[:3, :3], axis=0))
        t1c = t1c.astype(np.float32)
        yield Case(name, t1c, found, affine, brains.of(name, t1c, affine, (x, y, z)))
        done += 1
    print(f"{done} cases", flush=True)


# ------------------------------------------------------------------ the app's steps


@dataclass
class Placed:
    fits_as_stored: bool
    before: Placement | None
    now: Placement | None
    fit: sella.SellaFit | None


def place(case: Case) -> Placed:
    atlas = load_atlas()
    on_grid = case.t1c.shape == atlas.shape and np.allclose(
        case.spacing, 1.0, atol=0.01
    )
    found = registration.align(
        case.t1c, case.brain, case.spacing, on_grid=bool(on_grid)
    )
    before = found.placement
    if found.fits_as_stored or before is None:
        return Placed(found.fits_as_stored, before, before, None)
    fit = sella.locate(case.t1c, case.outline > 0, case.spacing, before, atlas=atlas)
    now = before if fit is None else replace(before, sella=fit.placement)
    return Placed(False, before, now, fit)


def facts(case: Case, placed: Placed, placement: Placement | None) -> MaskFacts | None:
    if placed.fits_as_stored:
        return mask_facts(case.outline, case.affine, Scheme.DATASET501)
    if placement is None:
        return None
    return placed_facts(
        case.outline, case.affine, Scheme.DATASET501, placement, atlas=load_atlas()
    )


def answer(found: MaskFacts | None) -> tuple[str, str, str]:
    """(side, regions on the facts card, the sellar region's own zone)."""
    if found is None:
        return Hemisphere.CANNOT_VERIFY.value, "", Involvement.UNCERTAIN.value
    zone = next(
        r for r in found.regions if r.region is Region.SELLAR_REGION
    ).overall.status
    involved = [
        r.region.value
        for r in found.regions
        if r.overall.status is Involvement.INVOLVED
    ]
    if found.side is Hemisphere.CANNOT_VERIFY:
        involved = []  # as the facts card
    return found.side.value, "; ".join(involved), zone.value


def run_cases(args: argparse.Namespace) -> list[dict[str, Any]]:
    rows = []
    for case in cases(args):
        started = time.perf_counter()
        placed = place(case)
        old = answer(facts(case, placed, placed.before))
        new_facts = facts(case, placed, placed.now)
        new = answer(new_facts)
        sides = new_facts.side_facts if new_facts else None
        row: dict[str, Any] = {
            "case": case.name,
            "tumor_ml": round(
                float((case.outline > 0).sum() * np.prod(case.spacing)) / 1000, 1
            ),
            "side_before": old[0],
            "regions_before": old[1],
            "sellar_before": old[2],
            "side_now": new[0],
            "regions_now": new[1],
            "sellar_now": new[2],
            "right_share": "" if sides is None else round(sides.right_fraction, 2),
            "own_position": placed.fits_as_stored,
            "sella": "" if placed.fit is None else placed.fit.reason or "used",
            "seconds": round(time.perf_counter() - started),
        }
        rows.append(row)
        print(row, flush=True)
    for when in ("before", "now"):
        given = sum(r[f"side_{when}"] != "cannot_verify" for r in rows)
        sellar = sum("sellar region" in r[f"regions_{when}"] for r in rows)
        print(
            f"{when}: side given in {given} of {len(rows)}, sellar region in {sellar}"
        )
        print("   ", dict(Counter(r[f"side_{when}"] for r in rows)))
    return rows


# ------------------------------------------------------------------ errors


def four(matrix: Any) -> Array:
    out = np.eye(4)
    out[:3] = np.asarray(matrix)[:3]
    return out


def apply(matrix: Array, points: Array) -> Array:
    return points @ matrix[:3, :3].T + matrix[:3, 3]


def moved(case: Case, degrees: Any, shift: Any) -> tuple[Case, Array]:
    """The scan turned about its brain and shifted, and the matrix old voxel -> new voxel."""
    turn = np.eye(3)
    for axis, angle in enumerate(np.radians(degrees)):
        a, b = [i for i in range(3) if i != axis]
        one = np.eye(3)
        one[a, a] = one[b, b] = np.cos(angle)
        one[a, b], one[b, a] = -np.sin(angle), np.sin(angle)
        turn = one @ turn
    size = np.diag(case.spacing)
    centre = np.argwhere(case.brain).mean(axis=0)
    matrix = np.eye(4)
    matrix[:3, :3] = np.linalg.inv(size) @ turn @ size
    matrix[:3, 3] = centre - matrix[:3, :3] @ centre + np.array(shift) / case.spacing
    back = np.linalg.inv(matrix)

    def sample(volume: Array, order: int) -> Array:
        return ndimage.affine_transform(volume, back[:3, :3], back[:3, 3], order=order)

    return (
        replace(
            case,
            t1c=np.clip(sample(case.t1c, 1), 0, None),
            outline=sample(case.outline, 0),
            brain=sample(case.brain.astype(np.uint8), 0) > 0,
        ),
        matrix,
    )


def apart(one: Array, two: Array, spacing: Any) -> Array:
    """Mean left-right, front-back, up-down difference in mm and the largest distance, over the
    sellar region. Both matrices: voxel of the scan -> voxel of the atlas."""
    zone = sella.zone_voxels(load_atlas())[::53]
    differ = (
        apply(np.linalg.inv(one), zone) - apply(np.linalg.inv(two), zone)
    ) * spacing
    return np.append(differ.mean(axis=0), np.linalg.norm(differ, axis=1).max())


def run_moved(args: argparse.Namespace) -> list[dict[str, Any]]:
    rows = []
    for case in cases(args):
        first = place(case)
        if first.before is None or first.fit is None:
            print(f"{case.name}: no closer placement, left out", flush=True)
            continue
        tumor = np.argwhere(case.outline > 0)
        ones = np.ones((len(tumor), 1))
        plane = np.array(first.fit.plane)
        for degrees, shift in MOVES[: args.moves]:
            other, matrix = moved(case, degrees, shift)
            again = place(other)
            if again.before is None or again.fit is None:
                print(f"{case.name} {degrees} {shift}: not placed", flush=True)
                continue
            whole = apart(
                four(again.before.matrix) @ matrix,
                four(first.before.matrix),
                case.spacing,
            )
            near = apart(
                four(again.fit.to_atlas) @ matrix,
                four(first.fit.to_atlas),
                case.spacing,
            )
            off = np.hstack([tumor, ones]) @ (
                np.array(again.fit.plane) @ matrix - plane
            )
            row = {
                "case": case.name,
                "turned": degrees,
                "shifted": shift,
                "brain_mm": whole.round(1).tolist(),
                "sella_mm": near.round(1).tolist(),
                "middle_mm": round(float(np.abs(off).max()), 1),
                "side": answer(facts(other, again, again.now))[0],
                "used": again.fit.reason or "used",
            }
            rows.append(row)
            print(row, flush=True)
    return rows


def run_known(args: argparse.Namespace) -> list[dict[str, Any]]:
    """The stored place of a scan on the atlas grid is the reference: the unit matrix."""
    atlas = load_atlas()
    rows = []
    anywhere = {"near_mm": float("inf")}
    is_near = sella.is_near
    for case in cases(args):
        found = registration.align(case.t1c, case.brain, case.spacing, on_grid=True)
        if not found.fits_as_stored or found.placement is None:
            print(f"{case.name}: does not lie on the atlas, no reference", flush=True)
            continue
        # The tumors here are elsewhere; only the place of the sella is asked.
        sella.is_near = lambda *a, **k: is_near(*a, **{**k, **anywhere})
        inside, sella.INSIDE_SHARE = sella.INSIDE_SHARE, 0.0
        try:
            fit = sella.locate(
                case.t1c, case.outline > 0, case.spacing, found.placement, atlas=atlas
            )
        except RuntimeError as exc:
            print(f"{case.name}: {exc}", flush=True)
            continue
        finally:
            sella.is_near, sella.INSIDE_SHARE = is_near, inside
        assert fit is not None
        middle = sella.zone_voxels(atlas).mean(axis=0)
        off = float(np.append(middle, 1) @ np.array(fit.plane)) - (
            middle[0] - atlas.midline_x
        )
        row = {
            "case": case.name,
            "brain_mm": apart(four(found.to_atlas), np.eye(4), case.spacing)
            .round(1)
            .tolist(),
            "sella_mm": apart(four(fit.to_atlas), np.eye(4), case.spacing)
            .round(1)
            .tolist(),
            "middle_mm": round(float(off), 1),
            "used": fit.reason or "used",
        }
        rows.append(row)
        print(row, flush=True)
    return rows


def summary(rows: list[dict[str, Any]]) -> None:
    for key in ("brain_mm", "sella_mm"):
        values = np.abs(np.array([r[key] for r in rows]))
        print(f"{key}: left-right, front-back, up-down, furthest point")
        print(
            "    mean",
            values.mean(axis=0).round(1),
            "largest",
            values.max(axis=0).round(1),
        )
    middle = np.abs([r["middle_mm"] for r in rows])
    print(f"middle_mm: mean {middle.mean():.1f}, largest {middle.max():.1f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["cases", "moved", "known"])
    ap.add_argument("--scans", type=Path, required=True)
    ap.add_argument("--labels", type=Path)
    ap.add_argument("--cases", type=Path, help="cases.csv: only its test split")
    ap.add_argument("--only", nargs="*", help="names that start with one of these")
    ap.add_argument("--hdbet", type=Path, help="HD-BET's model folder")
    ap.add_argument("--brains", type=Path, help="where brain masks are kept")
    ap.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    ap.add_argument("--moves", type=int, default=len(MOVES))
    ap.add_argument("--out", type=Path, help="a CSV file for the rows")
    args = ap.parse_args()
    rows = {"cases": run_cases, "moved": run_moved, "known": run_known}[args.what](args)
    if not rows:
        raise SystemExit("no case was measured")
    if args.what != "cases":
        summary(rows)
    if args.out:
        with args.out.open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
