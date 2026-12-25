"""The CGVM evaluation script (D146, D147): sentences, mistakes, split, tuning rule, bundle.
Synthetic masks on the small test atlas only; no BraTS data."""

from __future__ import annotations

import dataclasses
import importlib.util
import io
import json
import sys
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest

from app.cgvm.checker import CgvmReportChecker
from app.cgvm.mask_facts import Scheme, mask_facts, restatus
from app.cgvm.thresholds import THRESHOLDS, Thresholds
from app.inference.contract import Hemisphere
from app.models import InputType
from app.reports.claims import extract
from app.reports.contract import Report
from app.reports.interfaces import MaskFile
from app.worker.parsing.volume import nifti_gz
from tests.test_cgvm_mask_facts import ATLAS, SHAPE, box
from tests.test_reports import card

EVAL_DIR = Path(__file__).resolve().parents[2] / "ml" / "evaluation" / "cgvm"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, EVAL_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ev = _load("eval_cgvm")
EYE = np.eye(4)


def left_frontal_case() -> tuple[npt.NDArray[np.int16], list[Any]]:
    seg = box(np.zeros(SHAPE, dtype=np.int16), (8, 21), (38, 51), (8, 21), value=2)  # edema
    box(seg, (10, 19), (40, 49), (10, 19), value=1)  # core: 1 mL, left frontal
    core = mask_facts(seg, EYE, Scheme.BRATS2023, atlas=ATLAS)
    touched, whole_side = ev.whole_tumor_shares(seg, EYE, ATLAS)
    return seg, ev.build_items(core, touched, whole_side, number=7)


def test_correct_sentences_follow_the_truth_and_parse() -> None:
    _, items = left_frontal_case()
    kinds = {i.kind for i in items}
    assert {"side", "region", "absent_region", "absent_side", "volume", "size", "crossing"} <= kinds
    assert {"wrong_side", "wrong_lobe", "wrong_crossing", "negation_flipped"} <= kinds
    for item in items:
        assert extract(item.text), item.text  # every sentence makes a claim
    region = next(i for i in items if i.kind == "region")
    assert "left frontal lobe" in region.text


def test_the_checker_catches_every_mistake_on_a_clear_case_but_the_volume_floor() -> None:
    seg, items = left_frontal_case()
    core = mask_facts(seg, EYE, Scheme.BRATS2023, atlas=ATLAS)
    checks = ev.judge(items, core, THRESHOLDS, ATLAS)
    for item, check in zip(items, checks, strict=True):
        if item.correct or item.kind.startswith("wrong_volume"):
            # A 1 mL tumor: every volume within the 2 mL floor is accepted (weak spot, D146).
            assert check.status.value == "verified", item
        else:
            assert check.status.value == "contradicted", item


def test_items_are_the_same_every_time() -> None:
    assert left_frontal_case()[1] == left_frontal_case()[1]


def test_wrong_volume_is_off_by_at_least_thirty_percent() -> None:
    _, items = left_frontal_case()
    for item in items:
        if item.kind.startswith("wrong_volume"):
            (claim,) = extract(item.text)
            assert claim.value_ml is not None
            assert abs(claim.value_ml - 1.0) >= 0.3 - 0.05  # rounding to 0.1 mL


def test_truth_side_conventions() -> None:
    both = box(np.zeros(SHAPE, dtype=np.int16), (20, 39), (40, 49), (10, 19))
    facts = mask_facts(both, EYE, Scheme.BRATS2023, atlas=ATLAS)
    assert ev.truth_side(facts) is Hemisphere.BILATERAL
    callosum = box(np.zeros(SHAPE, dtype=np.int16), (27, 32), (20, 40), (25, 30))
    facts = mask_facts(callosum, EYE, Scheme.BRATS2023, atlas=ATLAS)
    assert ev.truth_side(facts) is Hemisphere.MIDLINE


def test_no_wrong_side_where_the_other_side_holds_five_percent() -> None:
    # 8 of 9 columns left: 11% right, so the truth stays left but no side is clearly wrong.
    seg = box(np.zeros(SHAPE, dtype=np.int16), (22, 30), (40, 49), (10, 19))
    core = mask_facts(seg, EYE, Scheme.BRATS2023, atlas=ATLAS)
    touched, whole_side = ev.whole_tumor_shares(seg, EYE, ATLAS)
    items = ev.build_items(core, touched, whole_side, number=3)
    assert ev.truth_side(core) is Hemisphere.LEFT
    assert not [i for i in items if i.kind in ("wrong_side", "absent_side")]


def test_restatus_equals_measuring_again() -> None:
    seg = box(np.zeros(SHAPE, dtype=np.int16), (10, 19), (30, 39), (10, 19))
    facts = mask_facts(seg, EYE, Scheme.BINARY, atlas=ATLAS)
    for setting in ev.grid_settings()[::37]:
        t = ev.thresholds_for(setting)
        assert restatus(facts, t) == mask_facts(seg, EYE, Scheme.BINARY, atlas=ATLAS, thresholds=t)


def test_check_measured_equals_check() -> None:
    seg, items = left_frontal_case()
    core = mask_facts(seg, EYE, Scheme.BRATS2023, atlas=ATLAS)
    report = Report(findings=[i.text for i in items], impression=["Review."], sources=[], model="m")
    checker = CgvmReportChecker(atlas=ATLAS, scheme=Scheme.BRATS2023)
    data = nifti_gz(seg.astype(np.uint8), EYE, orientation_known=True)
    full = checker.check(report, card(), MaskFile(path=Path("m"), read=lambda: data))
    assert full == checker.check_measured(report, core)


def test_split_is_seeded_and_disjoint() -> None:
    paths = [Path(f"case{i:03d}/seg.nii.gz") for i in range(150)]
    a, b = ev.split(paths), ev.split(list(reversed(paths)))
    assert a == b  # the input order does not matter
    assert len(a["tune"]) == 20 and len(a["test"]) == 100
    assert not {c.seg for c in a["tune"]} & {c.seg for c in a["test"]}
    assert [c.number for c in a["test"]] == list(range(21, 121))


def test_the_grid_holds_the_defaults() -> None:
    settings = ev.grid_settings()
    assert len(settings) == 288
    assert ev.default_setting() in settings
    assert ev.closeness(ev.default_setting()) == 0


def _row(i: int, caught: int, rate: float, close: float) -> dict[str, float]:
    return {"setting_id": i, "caught": caught, "false_flag_rate": rate, "closeness": close}


def test_the_tuning_rule() -> None:
    grid = [
        _row(0, 90, 0.06, 0.0),  # catches most, but flags too many
        _row(1, 80, 0.05, 0.5),  # exactly 5% is allowed
        _row(2, 80, 0.01, 0.2),  # same catch, closer to the defaults: chosen
        _row(3, 70, 0.00, 0.0),
    ]
    assert ev.choose(grid)["setting_id"] == 2
    assert ev.choose([_row(0, 90, 0.06, 0.0)]) is None


def test_rows_carry_no_case_identifier() -> None:
    seg, items = left_frontal_case()
    core = mask_facts(seg, EYE, Scheme.BRATS2023, atlas=ATLAS)
    whole = mask_facts((seg > 0).astype(np.uint8), EYE, Scheme.BINARY, atlas=ATLAS)
    case = ev.Case(5, Path("BraTS-GLI-99999-000/BraTS-GLI-99999-000-seg.nii.gz"))
    rows = ev.rows_for(
        "tune", case, ev.Measured(core, whole, items), "default", ev.default_setting(), ATLAS
    )
    assert rows and all("BraTS" not in str(v) for r in rows for v in r.values())


def test_the_bundle_holds_the_modules_and_a_matching_stub() -> None:
    build = _load("build_kaggle_script")
    with zipfile.ZipFile(io.BytesIO(build.bundle())) as z:
        names = set(z.namelist())
        stub = z.read("app/models/__init__.py").decode("utf-8")
    assert {"eval_cgvm.py", "app/cgvm/checker.py", "app/cgvm/atlas/sri24_regions12.nii.gz"} <= names
    namespace: dict[str, object] = {}
    exec(compile(stub, "stub", "exec"), namespace)  # noqa: S102  # our own generated stub
    assert {m.name: m.value for m in namespace["InputType"]} == {  # type: ignore[attr-defined]
        m.name: m.value for m in InputType
    }
    assert build.bundle() == build.bundle()  # same files, same bytes


def test_thresholds_replace_only_grid_values() -> None:
    t = ev.thresholds_for({"side_min_fraction": 0.8})
    assert dataclasses.replace(Thresholds(), side_min_fraction=0.8) == t


def test_the_app_runs_the_setting_that_was_evaluated() -> None:  # D197
    chosen = json.loads(
        (Path(str(ev.__file__)).parent / "results" / "chosen_setting.json").read_text(
            encoding="utf-8"
        )
    )["setting"]
    assert ev.thresholds_for(chosen) == THRESHOLDS


@pytest.mark.parametrize("kind", ["wrong_size_up", "wrong_size_down"])
def test_wrong_sizes_fall_outside_the_default_range(kind: str) -> None:
    seg, items = left_frontal_case()
    core = mask_facts(seg, EYE, Scheme.BRATS2023, atlas=ATLAS)
    (claim,) = extract(next(i for i in items if i.kind == kind).text)
    assert claim.max_diameter_mm is not None
    axial, d3 = core.largest_axial_diameter_mm, core.largest_diameter_3d_mm
    assert axial is not None
    assert not (axial - 5 <= claim.max_diameter_mm <= d3 + 5)
