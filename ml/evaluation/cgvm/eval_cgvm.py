"""CGVM evaluation with injected mistakes (D146, D147). No doctor labels needed.

For each BraTS 2023 glioma case: correct report sentences are written from the case's own
ground-truth mask (side, main regions, an absent lobe, volume, size, midline crossing), wrong copies
are made (wrong side, wrong lobe, volume off by 30% or more, wrong size, flipped crossing, flipped
negation), and the real checker cgvm-1 judges all of them. Counted per kind of sentence: caught
(contradicted), missed (verified), cannot verify, no claim found.

Modes:
  tune   20 cases: a threshold grid, the setting chosen by the fixed rule (D147).
  test   100 other cases, run once with the chosen setting (and the defaults, for comparison).
  smoke  every case found, defaults only (a local check on one case).

Runs on Kaggle through the generated bundle (build_kaggle_script.py), or locally:
    uv run --project backend python ml/evaluation/cgvm/eval_cgvm.py --mode smoke --data <BRATS_DIR>

Writes no case identifiers: cases are numbered by their place in the seeded shuffle. Nothing from
the scans is written except per-case measurements (volume, diameters, side shares).
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import json
import random
import subprocess
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import nibabel as nib
import numpy as np
import numpy.typing as npt

try:
    import app  # noqa: F401  # the Kaggle bundle puts the backend modules on the path
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))

from app.cgvm.atlas import REGION_CODES, Atlas, Side, label_value, load_atlas
from app.cgvm.checker import CgvmReportChecker
from app.cgvm.mask_facts import MaskFacts, Scheme, mask_facts, restatus
from app.cgvm.orientation import has_orientation, to_ras
from app.cgvm.thresholds import Thresholds
from app.inference.contract import FactsCard, Hemisphere, Region, TumorLabel, TumorType
from app.models import InputType
from app.reports.contract import Report, SentenceCheck, SentenceStatus
from app.reports.interfaces import MaskFile

SEED = 20261220
# The starting values. The app moved to the chosen setting (D197); "defaults" stays the old one
# here, so a run gives the same tables as D148 and D149.
DEFAULTS = Thresholds()
TUNE_CASES = 20
TEST_CASES = 100
MAX_FALSE_FLAG_RATE = 0.05  # D147
SPECIALIST = "Review by a qualified specialist is required."

# The threshold grid for tuning (D147). Every other threshold keeps its default.
GRID: dict[str, list[float]] = {
    "volume_claim_tolerance_fraction": [0.10, 0.15, 0.20],
    "volume_claim_tolerance_ml": [1.0, 2.0],
    "size_claim_tolerance_mm": [3.0, 5.0, 8.0],
    "involved_min_fraction": [0.05, 0.10],
    "not_involved_min_distance_mm": [3.0, 5.0],
    "side_min_fraction": [0.80, 0.90],
    "bilateral_min_ml_each_side": [1.0, 2.0],
}

# How the correct sentences are written: radiologist conventions, not the checker's zones (D146).
TRUTH_MIDLINE_FRACTION = 0.50  # midline if half the core is in midline structures
TRUTH_BILATERAL_FRACTION = (
    0.20  # bilateral if the smaller side holds a fifth of the core
)
TRUTH_REGION_FRACTION = (
    0.20  # main regions: a fifth of the core or more (at most 3; else the top)
)
TRUTH_MAX_REGIONS = 3
TRUTH_NO_CROSSING_FRACTION = (
    0.01  # "does not cross": under 1% of the core across the plane
)
TRUTH_CROSSING_FRACTION = 0.10  # "crosses": 10% or more across
ABSENT_SIDE_MAX_WHOLE_FRACTION = (
    0.01  # "no extension into the other side": under 1%, edema included
)
WRONG_SIDE_MAX_CORE_FRACTION = (
    0.05  # a wrong side only where under 5% of the core is there
)

LOBES = (
    Region.FRONTAL_LOBE,
    Region.PARIETAL_LOBE,
    Region.TEMPORAL_LOBE,
    Region.OCCIPITAL_LOBE,
)
NO_SIDE = {
    Region.CORPUS_CALLOSUM,
    Region.BRAINSTEM,
    Region.SELLAR_REGION,
    Region.VENTRICLES,
}
OPPOSITE = {Hemisphere.LEFT: Hemisphere.RIGHT, Hemisphere.RIGHT: Hemisphere.LEFT}

SIDE_TEMPLATES = {
    "lateral": (
        "The lesion is centered in the {side} hemisphere.",
        "A {side}-sided mass is seen.",
        "The tumor lies in the {side} cerebral hemisphere.",
    ),
    Hemisphere.BILATERAL: (
        "The tumor involves both hemispheres.",
        "A bilateral mass is seen.",
    ),
    Hemisphere.MIDLINE: (
        "A midline mass is seen.",
        "The tumor is centered in the midline.",
    ),
}
REGION_TEMPLATES = (
    "The tumor involves the {place}.",
    "There is a mass in the {place}.",
    "The lesion is located in the {place}.",
)
NEGATED_REGION_TEMPLATES = (
    "There is no involvement of the {place}.",
    "The {place} is spared.",
    "The {place} is not involved.",
)
VOLUME_TEMPLATES = (
    "The tumor volume is {v} mL.",
    "The lesion has a volume of approximately {v} cc.",
    "Estimated tumor volume is {v} ml.",
)
SIZE_MM_TEMPLATES = (
    "The mass measures {d} mm in greatest dimension.",
    "The tumor measures {d} mm.",
)
SIZE_CM_TEMPLATES = ("The lesion measures up to {c} cm.",)
CROSSES = ("The tumor crosses the midline.", "The mass extends across the midline.")
NOT_CROSSES = (
    "The tumor does not cross the midline.",
    "There is no extension across the midline.",
)
ABSENT_SIDE = "There is no extension into the {side} hemisphere."

CORRECT_KINDS = (
    "side",
    "region",
    "absent_region",
    "absent_side",
    "volume",
    "size",
    "crossing",
)
WRONG_KINDS = (
    "wrong_side",
    "wrong_lobe",
    "wrong_volume_up",
    "wrong_volume_down",
    "wrong_size_up",
    "wrong_size_down",
    "wrong_crossing",
    "negation_flipped",
)
SIZE_BUCKETS = ((0.0, 5.0), (5.0, 20.0), (20.0, 50.0), (50.0, float("inf")))


@dataclass(frozen=True)
class Item:
    kind: str
    correct: bool
    text: str


@dataclass(frozen=True)
class Case:
    number: int  # place in the seeded shuffle, from 1; never a BraTS identifier
    seg: Path


@dataclass
class Measured:
    core: MaskFacts
    whole: MaskFacts
    items: list[Item]


# ---------------------------------------------------------------------------- cases


def find_cases(root: Path) -> list[Path]:
    """Every *seg.nii* file under root, sorted by its path."""
    return sorted(p for p in root.rglob("*seg.nii*") if p.is_file())


def split(segs: list[Path]) -> dict[str, list[Case]]:
    order = sorted(
        segs
    )  # the same cases give the same split, whatever order they come in
    random.Random(SEED).shuffle(order)  # a seeded split, not security
    cases = [Case(i + 1, p) for i, p in enumerate(order)]
    return {
        "tune": cases[:TUNE_CASES],
        "test": cases[TUNE_CASES : TUNE_CASES + TEST_CASES],
        "smoke": cases,
    }


def default_data_dir() -> Path | None:
    kaggle = Path("/kaggle/input")
    if kaggle.is_dir():
        found = sorted(p for p in kaggle.rglob("brats_gli") if p.is_dir())
        if found:
            return found[0]
    return None


def check_alignment(seg: Path, atlas: Atlas) -> dict[str, float]:
    """D139: the case's brain (t1n above 0) against the atlas brain, as read and flipped."""
    image = next((p for p in sorted(seg.parent.glob("*t1n.nii*"))), None)
    if image is None:
        raise SystemExit("alignment check: no t1n image next to the first segmentation")
    loaded = nib.load(image)
    data, _ = to_ras(np.asarray(loaded.dataobj), loaded.affine)  # type: ignore[attr-defined]
    if data.shape != atlas.shape:
        raise SystemExit(f"alignment check: shape {data.shape} is not the atlas grid")
    brain = data > 0
    atlas_brain = (atlas.labels > 0) & (
        atlas.labels // 10 != REGION_CODES[Region.SELLAR_REGION]
    )

    def dice(a: npt.NDArray[np.bool_]) -> float:
        return float(2 * np.sum(a & atlas_brain) / (np.sum(a) + np.sum(atlas_brain)))

    result = {
        "as read": dice(brain),
        "front/back flipped": dice(np.flip(brain, axis=1)),
        "up/down flipped": dice(np.flip(brain, axis=2)),
    }
    if max(result, key=lambda k: result[k]) != "as read":
        raise SystemExit(f"alignment check failed: {result}")
    return result


# ---------------------------------------------------------------------------- sentences


def _volume_text(value: float) -> str:
    return f"{value:.0f}" if value >= 10 else f"{value:.1f}"


def _size_text(rng: random.Random, mm: float) -> str:
    if rng.random() < 0.5:
        return rng.choice(SIZE_MM_TEMPLATES).format(d=f"{mm:.0f}")
    return rng.choice(SIZE_CM_TEMPLATES).format(c=f"{mm / 10:.1f}")


def _side_sentence(rng: random.Random, side: Hemisphere) -> str:
    if side in OPPOSITE:
        return rng.choice(SIDE_TEMPLATES["lateral"]).format(side=side.value)
    return rng.choice(SIDE_TEMPLATES[side])


def _place(region: Region, side: Hemisphere | None) -> str:
    if side in OPPOSITE and region not in NO_SIDE:
        return f"{side.value} {region.value}"  # type: ignore[union-attr]
    return region.value


def _cap(text: str) -> str:
    return text[0].upper() + text[1:]


def truth_side(core: MaskFacts) -> Hemisphere:
    sf = core.side_facts
    if sf is None:
        return Hemisphere.CANNOT_VERIFY
    if sf.midline_structure_fraction >= TRUTH_MIDLINE_FRACTION:
        return Hemisphere.MIDLINE
    if min(sf.left_fraction, sf.right_fraction) >= TRUTH_BILATERAL_FRACTION:
        return Hemisphere.BILATERAL
    return (
        Hemisphere.LEFT if sf.left_fraction >= sf.right_fraction else Hemisphere.RIGHT
    )


def main_regions(core: MaskFacts) -> list[Region]:
    ranked = sorted(
        core.regions, key=lambda r: (-r.overall.fraction, list(Region).index(r.region))
    )
    chosen = [r.region for r in ranked if r.overall.fraction >= TRUTH_REGION_FRACTION]
    chosen = chosen[:TRUTH_MAX_REGIONS]
    if not chosen and ranked and ranked[0].overall.fraction > 0:
        chosen = [ranked[0].region]
    return chosen


def whole_tumor_shares(
    seg: npt.NDArray[np.integer], affine: npt.NDArray[np.float64], atlas: Atlas
) -> tuple[set[Region], dict[Hemisphere, float]]:
    """Regions holding any voxel of the whole tumor (edema included), and its share per side."""
    data, _ = to_ras(seg, affine)
    whole = data > 0
    labels = atlas.labels[whole]
    touched = {
        r for r in Region if np.isin(labels, [label_value(r, s) for s in Side]).any()
    }
    xs = np.argwhere(whole)[:, 0]
    right = float((xs > atlas.midline_x).mean())
    return touched, {Hemisphere.LEFT: 1.0 - right, Hemisphere.RIGHT: right}


def build_items(
    core: MaskFacts,
    touched: set[Region],
    whole_side: dict[Hemisphere, float],
    number: int,
) -> list[Item]:
    rng = random.Random(f"{SEED}-{number}")  # seeded wording, not security
    sf = core.side_facts
    if sf is None or core.largest_axial_diameter_mm is None:
        return []
    items: list[Item] = []
    side = truth_side(core)
    core_side = {Hemisphere.LEFT: sf.left_fraction, Hemisphere.RIGHT: sf.right_fraction}

    items.append(Item("side", True, _side_sentence(rng, side)))
    regions = main_regions(core)
    for region in regions:
        place = _place(region, side)
        items.append(
            Item("region", True, _cap(rng.choice(REGION_TEMPLATES).format(place=place)))
        )
    absent = [lobe for lobe in LOBES if lobe not in touched]
    if absent:
        lobe = rng.choice(absent)
        neg = rng.choice(NEGATED_REGION_TEMPLATES).format(place=lobe.value)
        items.append(Item("absent_region", True, _cap(neg)))
        aff = rng.choice(REGION_TEMPLATES).format(place=lobe.value)
        items.append(Item("wrong_lobe", False, _cap(aff)))
    if side in OPPOSITE:
        other = OPPOSITE[side]
        if whole_side[other] < ABSENT_SIDE_MAX_WHOLE_FRACTION:
            items.append(
                Item("absent_side", True, ABSENT_SIDE.format(side=other.value))
            )
        if core_side[other] < WRONG_SIDE_MAX_CORE_FRACTION:
            items.append(Item("wrong_side", False, _side_sentence(rng, other)))
            sided = [r for r in regions if r not in NO_SIDE]
            if sided:
                place = _place(sided[0], other)
                text = _cap(rng.choice(REGION_TEMPLATES).format(place=place))
                items.append(Item("wrong_side", False, text))
        items.append(
            Item("negation_flipped", False, ABSENT_SIDE.format(side=side.value))
        )
    if regions:
        place = _place(regions[0], side)
        neg = _cap(rng.choice(NEGATED_REGION_TEMPLATES).format(place=place))
        items.append(Item("negation_flipped", False, neg))

    volume = core.volume_ml
    items.append(
        Item(
            "volume", True, rng.choice(VOLUME_TEMPLATES).format(v=_volume_text(volume))
        )
    )
    for kind, low, high in (
        ("wrong_volume_up", 1.3, 2.0),
        ("wrong_volume_down", 0.3, 0.7),
    ):
        wrong = volume * rng.uniform(low, high)
        items.append(
            Item(
                kind, False, rng.choice(VOLUME_TEMPLATES).format(v=_volume_text(wrong))
            )
        )

    d3, axial = core.largest_diameter_3d_mm, core.largest_axial_diameter_mm
    items.append(Item("size", True, _size_text(rng, d3)))
    items.append(
        Item("wrong_size_up", False, _size_text(rng, max(1.5 * d3, d3 + 10.0)))
    )
    items.append(Item("wrong_size_down", False, _size_text(rng, 0.5 * axial)))

    across = min(sf.left_fraction, sf.right_fraction)
    if across < TRUTH_NO_CROSSING_FRACTION:
        items.append(Item("crossing", True, rng.choice(NOT_CROSSES)))
        items.append(Item("wrong_crossing", False, rng.choice(CROSSES)))
    elif across >= TRUTH_CROSSING_FRACTION:
        items.append(Item("crossing", True, rng.choice(CROSSES)))
        items.append(Item("wrong_crossing", False, rng.choice(NOT_CROSSES)))
    return items


# ---------------------------------------------------------------------------- checking


def thresholds_for(setting: dict[str, float]) -> Thresholds:
    return dataclasses.replace(DEFAULTS, **setting)


def default_setting() -> dict[str, float]:
    return {name: float(getattr(DEFAULTS, name)) for name in GRID}


def grid_settings() -> list[dict[str, float]]:
    settings: list[dict[str, float]] = [{}]
    for name, values in GRID.items():
        settings = [{**s, name: v} for s in settings for v in values]
    return settings


def closeness(setting: dict[str, float]) -> float:
    """Distance from the defaults: the sum of relative differences (the tie-break, D147)."""
    base = default_setting()
    return sum(abs(setting[k] - base[k]) / base[k] for k in GRID)


def report_of(items: list[Item]) -> Report:
    return Report(
        findings=[i.text for i in items],
        impression=[SPECIALIST],
        sources=[],
        model="eval",
    )


def judge(
    items: list[Item], facts: MaskFacts, t: Thresholds, atlas: Atlas
) -> list[SentenceCheck]:
    checker = CgvmReportChecker(atlas=atlas, thresholds=t, scheme=Scheme.BRATS2023)
    return checker.check_measured(report_of(items), restatus(facts, t)).findings


def end_to_end_matches(
    seg_path: Path, items: list[Item], core: MaskFacts, atlas: Atlas
) -> bool:
    """The real path (mask bytes, read_mask, measure) gives the same statuses as the shortcut."""
    data = seg_path.read_bytes()
    card = FactsCard(
        input_type=InputType.VOLUME_3D,
        is_brain_mri=True,
        tumor_present=True,
        tumor_type=TumorType(label=TumorLabel.GLIOMA, confidence=0.99, uncertain=False),
        hemisphere=Hemisphere.LEFT,
        regions=[],
        volume_ml=core.volume_ml,
        mask_file="masks/00000000-0000-4000-8000-000000000001.nii.gz",
    )
    checker = CgvmReportChecker(atlas=atlas, scheme=Scheme.BRATS2023)
    full = checker.check(
        report_of(items), card, MaskFile(path=seg_path, read=lambda: data)
    )
    return full.findings == checker.check_measured(report_of(items), core).findings


def measure(case: Case, atlas: Atlas) -> Measured:
    image = nib.load(case.seg)
    seg = np.asarray(image.dataobj)  # type: ignore[attr-defined]
    affine = np.asarray(image.affine, dtype=np.float64)  # type: ignore[attr-defined]
    if not has_orientation(image.header):
        raise ValueError("the segmentation records no orientation")
    if not np.issubdtype(seg.dtype, np.integer):
        seg = np.rint(seg).astype(np.int16)
    labels = set(np.unique(seg).tolist()) - {0}
    if not labels <= {1, 2, 3}:
        raise ValueError(f"labels {sorted(labels)} are not BraTS 2023")
    core = mask_facts(seg, affine, Scheme.BRATS2023, atlas=atlas)
    whole = mask_facts((seg > 0).astype(np.uint8), affine, Scheme.BINARY, atlas=atlas)
    touched, whole_side = whole_tumor_shares(seg, affine, atlas)
    items = build_items(core, touched, whole_side, case.number)
    if len(items) > 30:
        raise ValueError("more sentences than one report holds")
    return Measured(core, whole, items)


# ---------------------------------------------------------------------------- counting


def tally(rows: list[dict[str, Any]]) -> dict[str, Counter[str]]:
    by_kind: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        by_kind[row["kind"]][row["status"]] += 1
    return by_kind


def headline(rows: list[dict[str, Any]]) -> dict[str, float]:
    wrong = [r for r in rows if not r["correct"]]
    right = [r for r in rows if r["correct"]]

    def share(sub: list[dict[str, Any]], status: str) -> float:
        return sum(r["status"] == status for r in sub) / len(sub) if sub else 0.0

    return {
        "wrong": len(wrong),
        "caught": sum(r["status"] == SentenceStatus.CONTRADICTED for r in wrong),
        "caught_rate": share(wrong, SentenceStatus.CONTRADICTED),
        "wrong_cannot_verify_rate": share(wrong, SentenceStatus.CANNOT_VERIFY),
        "correct": len(right),
        "false_flags": sum(r["status"] == SentenceStatus.CONTRADICTED for r in right),
        "false_flag_rate": share(right, SentenceStatus.CONTRADICTED),
        "correct_verified_rate": share(right, SentenceStatus.VERIFIED),
        "correct_cannot_verify_rate": share(right, SentenceStatus.CANNOT_VERIFY),
        "no_claim_rate": share(rows, SentenceStatus.NO_LOCATION_CLAIM),
    }


def choose(grid: list[dict[str, Any]]) -> dict[str, Any] | None:
    """D147: most mistakes caught with correct sentences wrongly flagged at or under 5%; ties go
    to the setting closest to the defaults, then to the first in grid order."""
    eligible = [g for g in grid if g["false_flag_rate"] <= MAX_FALSE_FLAG_RATE + 1e-12]
    if not eligible:
        return None
    return min(eligible, key=lambda g: (-g["caught"], g["closeness"], g["setting_id"]))


def rows_for(
    split_name: str,
    case: Case,
    m: Measured,
    label: str,
    setting: dict[str, float],
    atlas: Atlas,
) -> list[dict[str, Any]]:
    t = thresholds_for(setting)
    rows: list[dict[str, Any]] = []
    for part, facts in (("core", m.core), ("whole", m.whole)):
        judged = restatus(facts, t)
        checks = judge(m.items, facts, t, atlas)
        for item, check in zip(m.items, checks, strict=True):
            sf = judged.side_facts
            rows.append(
                {
                    "split": split_name,
                    "case_no": case.number,
                    "part": part,
                    "setting": label,
                    "kind": item.kind,
                    "correct": item.correct,
                    "sentence": item.text,
                    "status": check.status.value,
                    "claim_statuses": ";".join(c.status.value for c in check.claims),
                    "evidence": check.evidence,
                    "measured_part": judged.part.value,
                    "volume_ml": round(judged.volume_ml, 3),
                    "core_volume_ml": round(m.core.volume_ml, 3),
                    "diameter_3d_mm": round(judged.largest_diameter_3d_mm, 2),
                    "axial_diameter_mm": round(
                        judged.largest_axial_diameter_mm or 0.0, 2
                    ),
                    "left_fraction": round(sf.left_fraction, 4) if sf else "",
                    "right_fraction": round(sf.right_fraction, 4) if sf else "",
                    "midline_fraction": round(sf.midline_structure_fraction, 4)
                    if sf
                    else "",
                    "side_fact": judged.side.value,
                    "crossing_fact": judged.midline_crossing.value,
                }
            )
    return rows


def grid_row(
    setting_id: int, setting: dict[str, float], measured: list[Measured], atlas: Atlas
) -> dict[str, Any]:
    t = thresholds_for(setting)
    rows: list[dict[str, Any]] = []
    for m in measured:
        for item, check in zip(m.items, judge(m.items, m.core, t, atlas), strict=True):
            rows.append(
                {"kind": item.kind, "correct": item.correct, "status": check.status}
            )
    return {
        "setting_id": setting_id,
        **setting,
        "closeness": closeness(setting),
        **headline(rows),
    }


# ---------------------------------------------------------------------------- output


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def summary_lines(rows: list[dict[str, Any]], label: str) -> list[str]:
    lines: list[str] = []
    for part in ("core", "whole"):
        sub = [r for r in rows if r["setting"] == label and r["part"] == part]
        if not sub:
            continue
        h = headline(sub)
        title = (
            "tumor core (decided target)"
            if part == "core"
            else "whole tumor (app today, D145)"
        )
        lines += [
            f"[{label} setting, {title}]",
            (
                f"  mistakes caught: {h['caught']} of {h['wrong']} ({h['caught_rate']:.1%}); "
                f"cannot verify {h['wrong_cannot_verify_rate']:.1%}"
            ),
            (
                f"  correct wrongly flagged: {h['false_flags']} of {h['correct']} "
                f"({h['false_flag_rate']:.1%}); verified {h['correct_verified_rate']:.1%}, "
                f"cannot verify {h['correct_cannot_verify_rate']:.1%}"
            ),
            f"  no claim found: {h['no_claim_rate']:.1%} of all sentences",
            f"  {'kind':<18}{'n':>5}{'verified':>10}{'contra':>8}{'cannot':>8}{'none':>6}",
        ]
        counts = tally(sub)
        for kind in (*CORRECT_KINDS, *WRONG_KINDS):
            c = counts.get(kind)
            if not c:
                continue
            n = sum(c.values())
            lines.append(
                f"  {kind:<18}{n:>5}{c['verified']:>10}{c['contradicted']:>8}"
                f"{c['cannot_verify']:>8}{c['no_location_claim']:>6}"
            )
        lines.append("  caught by core volume (volume and size mistakes):")
        for low, high in SIZE_BUCKETS:
            bucket = [
                r
                for r in sub
                if r["kind"].startswith(("wrong_volume", "wrong_size"))
                and low <= r["core_volume_ml"] < high
            ]
            if bucket:
                caught = sum(r["status"] == "contradicted" for r in bucket)
                name = (
                    f"{low:g}-{high:g} mL" if high != float("inf") else f">= {low:g} mL"
                )
                lines.append(f"    {name:<12} {caught} of {len(bucket)}")
        lines.append("")
    return lines


def git_commit() -> str:
    try:
        out = subprocess.run(  # fixed arguments, no shell
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            cwd=Path(__file__).parent,
        )
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main(argv: list[str] | None = None, commit: str | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=("tune", "test", "smoke"), required=True)
    parser.add_argument(
        "--data", type=Path, default=None, help="folder with the case folders"
    )
    parser.add_argument(
        "--out", type=Path, default=Path("."), help="where results are written"
    )
    parser.add_argument(
        "--setting",
        type=Path,
        default=None,
        help="test mode: chosen_setting.json from tune",
    )
    args = parser.parse_args(argv)
    commit = commit or git_commit()
    data = args.data or default_data_dir()
    if data is None or not data.is_dir():
        print("Give --data: the folder that holds the BraTS case folders.")
        return 1
    args.out.mkdir(parents=True, exist_ok=True)

    chosen: dict[str, float] | None = None
    if args.mode == "test":
        path = args.setting or args.out / "chosen_setting.json"
        if not path.is_file():
            print(
                f"Test mode needs the chosen setting ({path}); run tune first (D147)."
            )
            return 1
        chosen = {
            k: float(v)
            for k, v in json.loads(path.read_text("utf-8"))["setting"].items()
        }
        if set(chosen) != set(GRID):
            print("The chosen setting does not name every grid threshold.")
            return 1

    segs = find_cases(data)
    cases = split(segs)[args.mode]
    needed = {"tune": TUNE_CASES, "test": TEST_CASES, "smoke": 1}[args.mode]
    if len(cases) < needed:
        extra = " besides the 20 tuning cases" if args.mode == "test" else ""
        print(f"Found {len(segs)} cases; {args.mode} needs {needed}{extra}.")
        return 1
    atlas = load_atlas()
    alignment = check_alignment(cases[0].seg, atlas)

    started = time.monotonic()
    measured: list[tuple[Case, Measured]] = []
    skipped: Counter[str] = Counter()
    mismatches = 0
    for case in cases:
        try:
            m = measure(case, atlas)
        except ValueError as exc:
            skipped[type(exc).__name__ + ": " + str(exc)[:80]] += 1
            continue
        if not m.items:
            skipped["no sentences (orientation unknown)"] += 1
            continue
        if not end_to_end_matches(case.seg, m.items, m.core, atlas):
            mismatches += 1
        measured.append((case, m))
        print(f"  case {case.number}: {len(m.items)} sentences", flush=True)

    rows: list[dict[str, Any]] = []
    lines = [
        f"CGVM evaluation with injected mistakes: mode {args.mode}",
        (
            f"commit {commit}; seed {SEED}; cases found {len(segs)}, used {len(measured)}, "
            f"skipped {sum(skipped.values())}"
        ),
        "alignment (first case, Dice with the atlas brain): "
        + ", ".join(f"{k} {v:.3f}" for k, v in alignment.items()),
        f"end-to-end check (mask bytes vs measured facts): {mismatches} mismatching cases",
    ]
    lines += [f"  skipped: {n} x {reason}" for reason, n in skipped.items()]

    if args.mode == "tune":
        settings = grid_settings()
        grid = [
            grid_row(i, s, [m for _, m in measured], atlas)
            for i, s in enumerate(settings)
        ]
        write_csv(args.out / "grid_tune.csv", grid)
        pick = choose(grid)
        base = default_setting()
        base_row = next(g for g in grid if all(g[k] == base[k] for k in GRID))
        lines.append(
            f"grid: {len(grid)} settings on the core; defaults catch {base_row['caught']} of "
            f"{base_row['wrong']}, flag {base_row['false_flag_rate']:.1%} of correct sentences"
        )
        if pick is None:
            lines.append(
                "no setting keeps wrongly flagged correct sentences at or under 5%: none"
            )
        else:
            chosen = {k: float(pick[k]) for k in GRID}
            (args.out / "chosen_setting.json").write_text(
                json.dumps(
                    {"rule": "D147", "commit": commit, "setting": chosen}, indent=2
                ),
                encoding="utf-8",
            )
            lines.append(
                f"chosen (D147): setting {pick['setting_id']}, catches {pick['caught']} of "
                f"{pick['wrong']}, flags {pick['false_flag_rate']:.1%}: {json.dumps(chosen)}"
            )
    lines.append(f"defaults: {json.dumps(default_setting())}")
    lines.append("")

    for case, m in measured:
        rows += rows_for(args.mode, case, m, "default", default_setting(), atlas)
        if chosen is not None and chosen != default_setting():
            rows += rows_for(args.mode, case, m, "chosen", chosen, atlas)
    labels = ["chosen"] if any(r["setting"] == "chosen" for r in rows) else []
    for label in [*labels, "default"]:
        lines += summary_lines(rows, label)
    lines.append(f"runtime {time.monotonic() - started:.0f} s")

    write_csv(args.out / f"cgvm_eval_{args.mode}.csv", rows)
    text = "\n".join(lines) + "\n"
    (args.out / f"summary_{args.mode}.txt").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
