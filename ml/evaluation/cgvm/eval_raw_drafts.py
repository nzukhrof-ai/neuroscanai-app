"""What the language model really wrote, and who caught its mistakes (D204).

Each case goes through the app's own report path: facts card, reference library, local language
model, the writer's rules, and the checker cgvm-1. The report file keeps the raw draft (D200), so
this script can count, for every case:
  N  wrong claims in the raw draft (contradicted by the outline),
  A  those in sentences that the writer removed,
  B  wrong claims still in the final report, which cgvm-1 flagged.

Two ways to get the outline (--masks):
  predicted     T1C + T2 through the real 3D models, as in the app. Default: the six local cases.
  ground-truth  the expert's outline, no 3D model needed. Default: the 100 cases of the CGVM test
                split (same seed and numbers as eval_cgvm.py) and all pituitary test cases.

The card and the check use the same outline, so this measures the writing, not the outline.

Run from backend/ (docs/eval_raw_drafts.md):
    uv run python ../ml/evaluation/cgvm/eval_raw_drafts.py --masks predicted --cases D:/testdata/3d
    uv run python ../ml/evaluation/cgvm/eval_raw_drafts.py --masks ground-truth \
        --brats <folder> --pituitary <folder>

Results are saved after every case; the same command again continues a stopped run. results/ gets
numbers only. The texts go to raw_drafts/ (git-ignored): they may echo the reference papers.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import re
import subprocess
import sys
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import eval_cgvm  # also puts backend/ on the path
import nibabel as nib
import numpy as np
import numpy.typing as npt

# isort: split
from app.cgvm.atlas import Atlas, load_atlas
from app.cgvm.checker import CgvmReportChecker
from app.cgvm.mask_facts import GridError, Scheme, mask_facts
from app.cgvm.orientation import has_orientation
from app.cgvm.placement import Placement
from app.core.config import Settings, get_settings
from app.inference.contract import (
    FactsCard,
    Finding,
    Hemisphere,
    TumorLabel,
    build_facts_card,
)
from app.models import InputType, UploadFormat
from app.rag.llm import LocalOllama
from app.rag.prompt import prompt_fingerprint
from app.reports.build import build_report
from app.reports.contract import (
    ClaimCheck,
    ClaimType,
    FallbackReason,
    Fate,
    SentenceCheck,
    SentenceStatus,
    StoredReport,
)
from app.reports.interfaces import MaskFile, ReportWriter
from app.reports.registry import make_writer
from app.worker.parsing.volume import nifti_gz

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
RAW = HERE / "raw_drafts"  # git-ignored
REFERENCE = (
    RESULTS / "cgvm_eval_test.csv"
)  # core volume of each numbered test case (D149)

FULL_BRATS = 1251  # the case numbers depend on the whole list (D149)
PITUITARY_TEST = 28  # test cases of prep3d's cases.csv
SIX = (
    "GLI_01666_000",
    "MEN_01431_000",
    "PIT_90",
    "GLI_00000_000",
    "MEN_00010_000",
    "PIT_101",
)
# An expert gives a type, not a confidence, and the card needs one. The same for every case.
EXPERT_CONFIDENCE = 0.95
CORE_TOLERANCE_ML = 0.01  # the reference volumes are rounded to 0.001 mL

KINDS = ("side", "region", "volume", "size", "midline")
CONTRADICTED = SentenceStatus.CONTRADICTED
CANNOT = SentenceStatus.CANNOT_VERIFY
VERIFIED = SentenceStatus.VERIFIED

Row = dict[str, Any]


@dataclass(frozen=True)
class Case:
    """`name` is what the results show: BraTS cases of the split go by number only."""

    name: str
    group: str
    path: Path


@dataclass(frozen=True)
class Prepared:
    card: FactsCard
    mask: MaskFile | None
    outline_seconds: float


# ------------------------------------------------------------------------- counting


def kind_of(claim: ClaimCheck) -> str:
    if claim.type is ClaimType.VOLUME:
        return "volume"
    if claim.type is ClaimType.SIZE:
        return "size"
    if claim.type is ClaimType.MIDLINE_CROSSING:
        return "midline"
    return "region" if claim.region is not None else "side"


def _claims(checks: Iterable[SentenceCheck | None]) -> list[ClaimCheck]:
    return [claim for check in checks if check is not None for claim in check.claims]


def count(stored: StoredReport) -> Row:
    """The numbers of one report. Background sentences are general knowledge and not counted."""
    raw = stored.raw_draft
    written = [s for s in raw.sentences if s.section != "background"] if raw else []
    removed = [s for s in written if s.fate is Fate.REMOVED]
    final = _claims([*stored.checks.findings, *stored.checks.impression])
    raw_claims = _claims(s.check for s in written)
    removed_claims = _claims(s.check for s in removed)

    def number(
        claims: Sequence[ClaimCheck], kind: str | None, status: SentenceStatus | None
    ) -> int:
        return sum(
            (kind is None or kind_of(c) == kind)
            and (status is None or c.status is status)
            for c in claims
        )

    def counts(kind: str | None) -> dict[str, int]:
        return {
            "raw_claims": number(raw_claims, kind, None),
            "raw_verified": number(raw_claims, kind, VERIFIED),
            "raw_contradicted": number(raw_claims, kind, CONTRADICTED),
            "raw_cannot_verify": number(raw_claims, kind, CANNOT),
            "removed_contradicted": number(removed_claims, kind, CONTRADICTED),
            "final_claims": number(final, kind, None),
            "final_contradicted": number(final, kind, CONTRADICTED),
            "final_cannot_verify": number(final, kind, CANNOT),
        }

    return {
        "report": stored.fallback.value if stored.fallback else "model",
        "has_draft": raw is not None,
        "retried": bool(raw and raw.retried),
        "raw_sentences": len(written),
        "raw_background": len(raw.sentences) - len(written) if raw else 0,
        # Over 500 characters or with an impossible number: no claims could be read from them.
        "raw_unchecked": sum(s.check is None for s in written),
        "raw_left_out": raw.sentences_left_out if raw else 0,
        "removed_sentences": len(removed),
        "removed_by_reason": dict(sorted(Counter(s.reason for s in removed).items())),  # type: ignore[type-var]
        # Sentences whose every claim fits the outline, removed for another reason.
        "removed_verified_sentences": sum(
            s.check is not None and s.check.status is VERIFIED for s in removed
        ),
        **counts(None),
        "by_type": {kind: counts(kind) for kind in KINDS},
    }


# ------------------------------------------------------------------------- outlines


def as_dataset501(
    voxels: npt.NDArray[Any], *, pituitary: bool
) -> npt.NDArray[np.uint8]:
    """The expert's labels as the app stores a 3D mask: 1 tumor core, 2 edema (D178)."""
    labels = np.rint(np.asarray(voxels, dtype=np.float64)).astype(np.int16)
    allowed = {0, 1} if pituitary else {0, 1, 2, 3}
    if not set(np.unique(labels).tolist()) <= allowed:
        raise ValueError("the outline has labels that are not expected")
    out = np.zeros(labels.shape, dtype=np.uint8)
    out[np.isin(labels, (1, 3))] = 1
    out[labels == 2] = 2
    return out


def _mask_file(
    labels: npt.NDArray[np.uint8],
    affine: npt.NDArray[np.float64],
    known: bool,
    t2_unusable: bool,
    placement: Placement | None,
    misplaced: bool,
) -> MaskFile:
    data = nifti_gz(labels, affine, orientation_known=known)
    return MaskFile(
        path=Path("in-memory"),
        read=lambda: data,
        labels="dataset501",
        t2_unusable=t2_unusable,
        placement=placement,
        misplaced=misplaced,
    )


def _prepared(
    finding: Finding,
    labels: npt.NDArray[np.uint8],
    affine: npt.NDArray[np.float64],
    *,
    known: bool,
    t2_unusable: bool,
    threshold: float,
    seconds: float,
    placement: Placement | None = None,
    misplaced: bool = False,
) -> Prepared:
    """The card by the worker's own rules (app/worker/process.py)."""
    tumor = finding.label is not TumorLabel.NO_TUMOR
    card = build_facts_card(
        InputType.VOLUME_3D,
        finding,
        mask_id=uuid.uuid4() if tumor else None,
        uncertain_threshold=threshold,
        orientation_missing=not known,
        t2_unusable=t2_unusable,
    )
    mask = (
        _mask_file(labels, affine, known, t2_unusable, placement, misplaced)
        if tumor
        else None
    )
    return Prepared(card, mask, seconds)


def from_expert(case: Case, threshold: float, atlas: Atlas | None = None) -> Prepared:
    # The app's own side and regions. There is no scan to align here, only an outline on the atlas
    # grid, so its stored position counts, as in the recorded results (before D240).
    from app.inference.real3d.predict import location_from

    started = time.perf_counter()
    loaded = nib.load(case.path)
    known = has_orientation(loaded.header)
    image = nib.as_closest_canonical(loaded)
    affine = np.asarray(image.affine, dtype=np.float64)
    pituitary = case.group == "pituitary"
    labels = as_dataset501(np.asarray(image.dataobj), pituitary=pituitary)
    if not labels.any():
        raise ValueError("the outline is empty")
    side, regions = Hemisphere.CANNOT_VERIFY, ()
    if known:
        with contextlib.suppress(GridError):
            measured = mask_facts(
                labels, affine, Scheme.DATASET501, atlas=atlas or load_atlas()
            )
            side, regions, _ = location_from(measured)
    voxel_ml = abs(float(np.linalg.det(affine[:3, :3]))) / 1000
    finding = Finding(
        is_brain_mri=True,
        label=TumorLabel.PITUITARY if pituitary else TumorLabel.GLIOMA,
        confidence=EXPERT_CONFIDENCE,
        hemisphere=side,
        regions=regions,
        volume_ml=round(float((labels == 1).sum()) * voxel_ml, 1),
    )
    return _prepared(
        finding, labels, affine, known=known, t2_unusable=False, threshold=threshold,
        seconds=time.perf_counter() - started,
    )  # fmt: skip


def cache_file(case: Case, device: str) -> Path:
    return RAW / "outlines" / f"{case.name}_{device}.npz"


def segment(cases: Sequence[Case], device: str, settings: Settings) -> None:
    """The real 3D models on each case, kept in raw_drafts/outlines. Runs in its own process: the
    3D models and the language model do not fit in 16 GB together."""
    import torch
    from app.inference.real3d import predict
    from app.inference.real3d.loading import (
        load_brain_mask,
        load_classifier,
        load_segmentation,
    )
    from app.worker.parsing.clean import clean_study

    if settings.seg3d_model_dir is None or settings.cls3d_model_dir is None:
        raise SystemExit("set SEG3D_MODEL_DIR and CLS3D_MODEL_DIR in .env")
    if device == "cpu":
        torch.set_num_threads(4)
    models = predict.Models(
        load_segmentation(settings.seg3d_model_dir),
        load_classifier(settings.cls3d_model_dir),
        load_brain_mask(settings.hdbet_model_dir),
    )
    for case in cases:
        started = time.perf_counter()
        t1c, t2 = (
            (case.path / f"{case.name}_000{k}.nii.gz").read_bytes() for k in (0, 1)
        )
        study = clean_study((UploadFormat.NIFTI_GZ, t1c), (UploadFormat.NIFTI_GZ, t2))
        result = predict.analyze_study(
            models, study.t1c.pixels, study.t2_voxels, study.affine, study.orientation_known,
            options=predict.Options(device, "on"),  # mirroring as in these results
        )  # fmt: skip
        target = cache_file(case, device)
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(
            ".part.npz"
        )  # a stopped run leaves no half file behind
        np.savez_compressed(
            part,
            labels=result.labels.astype(np.uint8),
            affine=study.affine,
            known=study.orientation_known,
            t2_unusable=study.t2_empty,
            finding=result.finding.model_dump_json(),
            location=json.dumps(result.details["location"] or {}),
            seconds=time.perf_counter() - started,
        )
        part.replace(target)
        print(f"{case.name}: outlined", flush=True)


def from_models(case: Case, device: str, threshold: float) -> Prepared:
    with np.load(cache_file(case, device), allow_pickle=False) as kept:
        # Outlines kept before D240 have no "location": their stored position counts.
        location = json.loads(str(kept["location"])) if "location" in kept else {}
        stored = location.get("placement")
        return _prepared(
            Finding.model_validate_json(str(kept["finding"])),
            kept["labels"],
            kept["affine"],
            known=bool(kept["known"]),
            t2_unusable=bool(kept["t2_unusable"]),
            threshold=threshold,
            seconds=float(kept["seconds"]),
            placement=Placement.from_json(stored) if stored else None,
            misplaced=location.get("misplaced") is True,
        )


# ------------------------------------------------------------------------- which cases


def measured_ml(path: Path) -> float:
    """The volume D149 measured: the tumor core, or the whole tumor if the core is under 1 mL."""
    image = nib.load(path)
    labels = np.rint(np.asarray(image.dataobj, dtype=np.float32))
    voxel_ml = abs(float(np.linalg.det(image.affine[:3, :3]))) / 1000
    core = round(float(np.isin(labels, (1, 3)).sum()) * voxel_ml, 9)
    if core < eval_cgvm.DEFAULTS.core_min_ml:
        return float((labels > 0).sum()) * voxel_ml
    return core


def reference_volumes(path: Path = REFERENCE) -> dict[int, float]:
    with path.open(encoding="utf-8", newline="") as f:
        return {
            int(r["case_no"]): float(r["core_volume_ml"]) for r in csv.DictReader(f)
        }


def check_numbers(
    cases: Sequence[eval_cgvm.Case],
    reference: dict[int, float],
    measure: Callable[[Path], float] = measured_ml,
) -> None:
    """The same number must be the same patient as in D149: compared by measured volume."""
    wrong = [
        c.number for c in cases
        if c.number not in reference or abs(measure(c.seg) - reference[c.number]) > CORE_TOLERANCE_ML
    ]  # fmt: skip
    if wrong:
        raise SystemExit(
            f"{len(wrong)} of {len(cases)} cases are not the cases of the CGVM test (D149), for "
            f"example number {wrong[0]}: the folder holds another set of cases"
        )


def brats_cases(
    root: Path, *, trial: bool, reference: dict[int, float] | None = None
) -> list[Case]:
    segs = eval_cgvm.find_cases(root)
    if trial:
        chosen = eval_cgvm.split(segs)["smoke"]
    elif len(segs) != FULL_BRATS:
        raise SystemExit(
            f"{len(segs)} BraTS cases found, not {FULL_BRATS}. The case numbers depend on the "
            "whole list, so this would not be the CGVM test split. For a try-out use --trial."
        )
    else:
        chosen = eval_cgvm.split(segs)["test"]
        check_numbers(chosen, reference or reference_volumes())
    prefix = "trial" if trial else "brats"
    return [Case(f"{prefix}_{c.number:03d}", "brats", c.seg) for c in chosen]


def pituitary_cases(root: Path, cases_csv: Path, *, trial: bool) -> list[Case]:
    """Test cases of cases.csv, as prep3d's label file (PIT_101.nii.gz) or the original one
    (101_tumour.nii.gz)."""
    with cases_csv.open(encoding="utf-8", newline="") as f:
        names = [
            r["case"]
            for r in csv.DictReader(f)
            if r["split"] == "test" and r["tumor_type"] == "pituitary"
        ]
    files: dict[str, Path] = {}
    for path in sorted(root.rglob("*.nii*")):
        stem = path.name.split(".nii")[0]
        name = re.sub(r"^(.+)_tumour$", r"PIT_\1", stem)
        files.setdefault(name, path)
    missing = [n for n in names if n not in files]
    if not trial and (missing or len(names) != PITUITARY_TEST):
        raise SystemExit(
            f"{len(names) - len(missing)} of {PITUITARY_TEST} pituitary test cases found. "
            "For a try-out use --trial."
        )
    return [Case(n, "pituitary", files[n]) for n in names if n in files]


# ------------------------------------------------------------------------- run and store


def one_case(
    case: Case, prepare: Callable[[Case], Prepared], writer: ReportWriter
) -> tuple[Row, StoredReport | None]:
    """A case that fails becomes a row that says so; the run goes on."""
    row: Row = {"case": case.name, "group": case.group}
    started = time.perf_counter()
    try:
        ready = prepare(case)
        row |= {
            "outline_seconds": round(ready.outline_seconds, 1),
            "card_type": ready.card.tumor_type.label.value
            if ready.card.tumor_type
            else None,
            "card_side": ready.card.hemisphere.value if ready.card.hemisphere else None,
            "card_volume_ml": ready.card.volume_ml,
        }
        started = time.perf_counter()
        stored = build_report(writer, CgvmReportChecker(), ready.card, ready.mask)
    except (ValueError, OSError) as exc:
        # The class only: the message may hold text of the draft or a path.
        failed = {"report": f"failed: {type(exc).__name__}", "has_draft": False}
        return {
            **row,
            **failed,
            "seconds": round(time.perf_counter() - started, 1),
        }, None
    row["seconds"] = round(time.perf_counter() - started, 1)
    return {**row, **count(stored)}, stored


def finished(row: Row) -> bool:
    """A failed case, or one where the model gave no answer in time, is tried again."""
    again = (FallbackReason.MODEL_UNAVAILABLE, FallbackReason.LIBRARY_UNAVAILABLE)
    return not (row["report"].startswith("failed") or row["report"] in again)


def _sum(rows: Iterable[Row], key: str, kind: str | None = None) -> int:
    return sum((r["by_type"][kind] if kind else r).get(key, 0) for r in rows)


def headline(rows: Sequence[Row]) -> str:
    drafts = [r for r in rows if r.get("has_draft")]
    counted = [r for r in rows if "raw_claims" in r]
    n, a = _sum(drafts, "raw_contradicted"), _sum(drafts, "removed_contradicted")
    b = _sum(counted, "final_contradicted")
    text = (
        f"In {len(drafts)} drafts the model made {n} wrong claims (side, region, volume, size, "
        f"midline); the writer removed {a}, CGVM flagged {b} in the final reports."
    )
    if len(drafts) < len(rows):
        text += f" {len(rows) - len(drafts)} of {len(rows)} cases gave no draft and are not in these numbers."
    return text


def markdown(rows: Sequence[Row], about: Row, title: str) -> str:
    def table(head: Sequence[str], lines: Iterable[Sequence[object]]) -> list[str]:
        body = ["| " + " | ".join(str(c) for c in line) + " |" for line in lines]
        return ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head), *body, ""]

    def reasons(found: dict[str, int]) -> str:
        return "; ".join(f"{k} {v}" for k, v in found.items()) or "-"

    out = [f"# {title}", "", f"**{headline(rows)}**", ""]
    if about["trial"]:
        out += [
            "**Try-out: these are not the cases of the test split, so this is not a result.**",
            "",
        ]
    counted = [r for r in rows if "raw_claims" in r]
    keys = ("raw_sentences", "raw_claims", "raw_contradicted", "removed_contradicted",
            "removed_sentences")  # fmt: skip
    last = ("final_contradicted", "final_cannot_verify")
    lines: list[list[object]] = []
    for r in rows:
        if "raw_claims" not in r:
            blank = ["-"] * (len(keys) + 1 + len(last))
            lines.append([r["case"], r["report"], *blank, r["seconds"]])
            continue
        lines.append([r["case"], r["report"], *(r[k] for k in keys), reasons(r["removed_by_reason"]),
                      *(r[k] for k in last), r["seconds"]])  # fmt: skip
    all_reasons: Counter[str] = Counter()
    for r in counted:
        all_reasons.update(r["removed_by_reason"])
    lines.append(["**All**", f"{sum(r['report'] == 'model' for r in rows)} by the model",
                  *(_sum(counted, k) for k in keys), "see below",
                  *(_sum(counted, k) for k in last), round(sum(r["seconds"] for r in rows), 1)])  # fmt: skip
    out += table(
        ["Case", "Report", "Raw sentences", "Raw claims", "Raw contradicted", "of those removed",
         "Removed sentences", "Removed by reason", "Final contradicted", "Final cannot verify",
         "Report seconds"], lines)  # fmt: skip

    columns = ("raw_claims", "raw_verified", "raw_contradicted", "raw_cannot_verify",
               "removed_contradicted", "final_claims", "final_contradicted", "final_cannot_verify")  # fmt: skip
    head = ["Kind of claim", "Raw claims", "verified", "contradicted", "cannot verify",
            "contradicted, removed", "Final claims", "contradicted", "cannot verify"]  # fmt: skip
    groups = list(dict.fromkeys(r["group"] for r in counted))
    for group in ["all", *(groups if len(groups) > 1 else [])]:
        some = [r for r in counted if group in ("all", r["group"])]
        out += [f"## By kind of claim: {group} ({len(some)} reports)", ""]
        out += table(head, [[k, *(_sum(some, c, k) for c in columns)] for k in KINDS])
    out += ["## Sentences removed, by reason", ""]
    out += table(["Reason", "Sentences"], all_reasons.most_common())
    out += [
        (
            f"Removed although every claim fits the outline: {_sum(counted, 'removed_verified_sentences')}. "
            f"Raw sentences no claim could be read from: {_sum(counted, 'raw_unchecked')}. "
            f"Second attempts after a broken reply: {sum(r['retried'] for r in counted)}."
        ),
        "",
        "Settings: " + ", ".join(f"{k} {v}" for k, v in about.items()) + ".",
        "",
    ]
    return "\n".join(out)


def save(name: str, rows: Sequence[Row], about: Row) -> None:
    RESULTS.mkdir(exist_ok=True)
    stored = {"about": about, "cases": list(rows)}
    target = RESULTS / f"{name}.json"
    part = target.with_suffix(".part")
    part.write_text(json.dumps(stored, indent=1) + "\n", encoding="utf-8", newline="\n")
    part.replace(target)
    flat = []
    for r in rows:
        line = {k: v for k, v in r.items() if k not in ("by_type", "removed_by_reason")}
        line["removed_by_reason"] = json.dumps(r.get("removed_by_reason", {}))
        for kind, numbers in r.get("by_type", {}).items():
            line |= {f"{kind}_{k}": v for k, v in numbers.items()}
        flat.append(line)
    columns = list(dict.fromkeys(k for line in flat for k in line))
    with (RESULTS / f"{name}.csv").open("w", encoding="utf-8", newline="") as f:
        out = csv.DictWriter(f, columns, lineterminator="\n")
        out.writeheader()
        out.writerows(flat)
    title = f"Raw drafts, {about['masks']} outlines"
    (RESULTS / f"{name}.md").write_text(
        markdown(rows, about, title), encoding="utf-8", newline="\n"
    )


def load(name: str, about: Row) -> dict[str, Row]:
    path = RESULTS / f"{name}.json"
    if not path.exists():
        return {}
    stored = json.loads(path.read_text(encoding="utf-8"))
    if stored["about"] != about:
        raise SystemExit(
            f"{path.name} was made with other settings. Move it away first; nothing was changed."
        )
    return {r["case"]: r for r in stored["cases"]}


def arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ap.add_argument("--masks", choices=["predicted", "ground-truth"], required=True)
    ap.add_argument(
        "--cases", type=Path, help="predicted: folder with <case>/<case>_0000.nii.gz"
    )
    ap.add_argument(
        "--only", nargs="+", help="predicted: these cases instead of the six"
    )
    ap.add_argument(
        "--device", choices=["cpu", "cuda"], default="cpu", help="predicted"
    )
    ap.add_argument("--brats", type=Path, help="ground-truth: the BraTS glioma folder")
    ap.add_argument(
        "--pituitary", type=Path, help="ground-truth: folder with the outlines"
    )
    ap.add_argument("--cases-csv", type=Path, help="default: cases.csv in --pituitary")
    ap.add_argument(
        "--trial", action="store_true", help="ground-truth: whatever cases are there"
    )
    ap.add_argument(
        "--limit", type=int, help="the first cases of each group; run again for more"
    )
    ap.add_argument(
        "--timeout", type=float, default=1800.0, help="seconds for one model answer"
    )
    ap.add_argument("--segment-only", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)  # fmt: skip
    if args.masks == "predicted" and args.cases is None:
        ap.error("--masks predicted needs --cases")
    if args.masks == "ground-truth" and not (args.brats or args.pituitary):
        ap.error("--masks ground-truth needs --brats, --pituitary or both")
    if args.masks == "ground-truth" and not (
        args.brats and args.pituitary or args.trial
    ):
        ap.error("the full run needs both --brats and --pituitary; for a try-out add --trial")  # fmt: skip
    if args.limit is not None and args.limit < 1:
        ap.error("--limit must be 1 or more")
    return args


def chosen_cases(args: argparse.Namespace) -> list[Case]:
    groups: list[list[Case]] = []
    if args.masks == "predicted":
        names = args.only or SIX
        groups.append([Case(n, "six", args.cases / n) for n in names])
        for case in groups[0]:
            if not (case.path / f"{case.name}_0000.nii.gz").is_file():
                raise SystemExit(f"{case.name}: no T1C file in the --cases folder")
    else:
        if args.brats:
            groups.append(brats_cases(args.brats, trial=args.trial))
        if args.pituitary:
            table = args.cases_csv or args.pituitary / "cases.csv"
            groups.append(pituitary_cases(args.pituitary, table, trial=args.trial))
    cases = [c for group in groups for c in group[: args.limit]]
    if not cases:
        raise SystemExit("no cases found")
    return cases


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = arguments(argv)
    settings = get_settings().model_copy(update={"report_writer": "rag-report-1"})
    cases = chosen_cases(args)
    if args.segment_only:
        segment(
            [c for c in cases if not cache_file(c, args.device).exists()],
            args.device,
            settings,
        )
        return 0

    checker = CgvmReportChecker()
    about: Row = {
        "masks": args.masks,
        "trial": bool(args.trial),
        "device": args.device if args.masks == "predicted" else None,
        "language_model": settings.report_llm_model,
        "prompt": prompt_fingerprint(),
        "checker": checker.name,
        "uncertain_threshold": settings.uncertain_threshold,
    }
    name = f"raw_drafts_{args.masks.replace('-', '_')}" + (
        "_trial" if args.trial else ""
    )
    rows = load(name, about)
    todo = [c for c in cases if c.name not in rows or not finished(rows[c.name])]
    print(f"{len(cases)} cases, {len(cases) - len(todo)} already done", flush=True)

    client = LocalOllama(settings.ollama_host, timeout_s=args.timeout)
    writer = make_writer(settings, client=client)
    if args.masks == "predicted":
        if any(not cache_file(c, args.device).exists() for c in todo):
            writer.release()  # type: ignore[attr-defined]  # make room for the 3D models
            subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), *argv, "--segment-only"],
                check=True,
            )  # fmt: skip

        def prepare(case: Case) -> Prepared:
            return from_models(case, args.device, settings.uncertain_threshold)
    else:

        def prepare(case: Case) -> Prepared:
            return from_expert(case, settings.uncertain_threshold)

    if todo and not writer.warm():  # type: ignore[attr-defined]
        raise SystemExit("the local language model did not start: is Ollama running?")
    texts = RAW / name
    texts.mkdir(parents=True, exist_ok=True)
    for i, case in enumerate(todo, 1):
        row, stored = one_case(case, prepare, writer)
        rows[case.name] = row
        if stored is not None:
            (texts / f"{case.name}.json").write_text(
                stored.model_dump_json(indent=1), encoding="utf-8", newline="\n"
            )
        save(name, sorted(rows.values(), key=lambda r: (r["group"], r["case"])), about)
        print(
            f"[{i}/{len(todo)}] {case.name}: {row['report']}, "
            f"{row.get('raw_contradicted', '-')} wrong of {row.get('raw_claims', '-')} claims in the "
            f"draft, {row.get('final_contradicted', '-')} in the report, {row['seconds']} s",
            flush=True,
        )
    print(headline([*rows.values()]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
