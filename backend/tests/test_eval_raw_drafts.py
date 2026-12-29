"""The raw-draft evaluation script (D204). Synthetic outlines and a scripted language model only;
the runs with the real models are local (docs/eval_raw_drafts.md)."""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import nibabel as nib
import numpy as np
import numpy.typing as npt
import pytest

from app.cgvm.atlas import Side, label_value, load_atlas
from app.cgvm.placement import Placement
from app.inference.contract import Finding, Hemisphere, Region, TumorLabel
from app.rag.llm import LlmUnavailableError
from app.reports.contract import StoredReport
from tests.test_llm_writer import FakeModel, reply, writer

EVAL_DIR = Path(__file__).resolve().parents[2] / "ml" / "evaluation" / "cgvm"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, EVAL_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ev = _load("eval_cgvm")  # the script imports it by this name
rd = _load("eval_raw_drafts")


def save_nifti(
    path: Path, labels: npt.NDArray[Any], affine: npt.NDArray[Any] | None = None
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = nib.Nifti1Image(labels, np.eye(4))
    image.header.set_sform(image.affine, code=1)
    nib.save(image, path)
    return path


def left_frontal(shape: tuple[int, ...] = (240, 240, 155)) -> npt.NDArray[np.uint8]:
    """BraTS 2023 labels in the left frontal lobe: core 1 and 3 (16 mL), edema 2 round it."""
    atlas = load_atlas().labels
    lobe = np.argwhere(atlas == label_value(Region.FRONTAL_LOBE, Side.LEFT))
    x, y, z = np.round(lobe.mean(0)).astype(int)
    seg = np.zeros(shape, dtype=np.uint8)
    seg[x - 12 : x + 12, y - 12 : y + 12, z - 12 : z + 12] = 2
    seg[x - 10 : x + 10, y - 10 : y + 10, z - 20 : z + 20] = 3
    seg[x - 5 : x + 5, y - 5 : y + 5, z - 5 : z + 5] = 1
    return seg


@pytest.fixture
def brats(tmp_path: Path) -> Any:
    return rd.Case("brats_021", "brats", save_nifti(tmp_path / "a-seg.nii.gz", left_frontal()))


def run(case: Any, model: FakeModel) -> tuple[dict[str, Any], StoredReport | None]:
    row, stored = rd.one_case(case, lambda c: rd.from_expert(c, 0.7), writer(model))
    return row, stored


def test_the_card_comes_from_the_expert_outline(brats: Any) -> None:
    ready = rd.from_expert(brats, 0.7)
    assert ready.card.tumor_type.label is TumorLabel.GLIOMA
    assert not ready.card.tumor_type.uncertain
    assert ready.card.hemisphere is Hemisphere.LEFT
    assert Region.FRONTAL_LOBE in ready.card.regions
    assert ready.card.volume_ml == 16.0  # labels 1 and 3, without the edema
    assert ready.mask.labels == "dataset501"


def test_wrong_claims_are_counted_by_kind_and_by_who_caught_them(brats: Any) -> None:
    model = FakeModel(
        reply(
            ["The tumor is in the right hemisphere.", "The tumor volume is 90 ml.",
             "The tumor crosses the midline.", "The tumor involves the left frontal lobe."],
            ["The tumor is in the left occipital lobe."],
        )
    )  # fmt: skip
    row, stored = run(brats, model)
    assert stored is not None and stored.checker == "cgvm-1"
    assert (row["report"], row["raw_sentences"]) == ("model", 5)
    wrong = {k: v["raw_contradicted"] for k, v in row["by_type"].items()}
    assert wrong == {"side": 1, "region": 1, "volume": 1, "size": 0, "midline": 1}
    assert row["raw_contradicted"] == row["removed_contradicted"] == 4
    assert row["final_contradicted"] == 0
    assert row["by_type"]["region"]["raw_verified"] == 1
    assert sum(row["removed_by_reason"].values()) == row["removed_sentences"] >= 4
    assert "made 4 wrong claims" in rd.headline([row])
    assert "removed 4, CGVM flagged 0" in rd.headline([row])


def test_off_the_atlas_grid_only_volume_and_size_are_judged(tmp_path: Path) -> None:
    seg = np.zeros((60, 70, 50), dtype=np.uint8)
    seg[20:30, 20:30, 20:30] = 1  # 1 mL
    case = rd.Case("PIT_1", "pituitary", save_nifti(tmp_path / "PIT_1.nii.gz", seg))
    ready = rd.from_expert(case, 0.7)
    assert ready.card.tumor_type.label is TumorLabel.PITUITARY
    assert (ready.card.hemisphere, ready.card.regions) == (Hemisphere.CANNOT_VERIFY, [])
    row, _ = run(
        case, FakeModel(reply(["The tumor is on the left.", "The volume is 9 ml."], ["A tumor."]))
    )
    assert row["by_type"]["side"]["raw_cannot_verify"] == 1
    assert row["by_type"]["volume"]["raw_contradicted"] == 1


def test_a_case_without_a_draft_or_with_an_error_is_a_row_and_is_tried_again(
    brats: Any, tmp_path: Path
) -> None:
    row, stored = run(brats, FakeModel(LlmUnavailableError("too slow")))
    assert stored is not None and not row["has_draft"] and not rd.finished(row)
    empty = rd.Case("x", "brats", save_nifti(tmp_path / "e.nii.gz", np.zeros((9, 9, 9), np.uint8)))
    failed, none = run(empty, FakeModel())
    assert none is None and failed["report"] == "failed: ValueError" and not rd.finished(failed)
    assert "2 of 2 cases gave no draft" in rd.headline([row, failed])
    about = {"masks": "ground-truth", "trial": False}
    assert "failed: ValueError" in rd.markdown([row, failed], about, "T")


def test_unexpected_labels_are_refused() -> None:
    with pytest.raises(ValueError, match="labels"):
        rd.as_dataset501(np.array([0, 4]), pituitary=False)
    with pytest.raises(ValueError, match="labels"):
        rd.as_dataset501(np.array([0, 2]), pituitary=True)
    assert rd.as_dataset501(np.array([0, 1, 2, 3]), pituitary=False).tolist() == [0, 1, 2, 1]


def test_the_split_needs_the_whole_list_and_the_same_patients(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "a-seg.nii.gz").touch()
    with pytest.raises(SystemExit, match="1 BraTS cases found, not 1251"):
        rd.brats_cases(tmp_path, trial=False)
    assert [c.name for c in rd.brats_cases(tmp_path, trial=True)] == ["trial_001"]
    cases = [ev.Case(21, Path("a")), ev.Case(22, Path("b"))]
    rd.check_numbers(cases, {21: 5.0, 22: 7.0}, {Path("a"): 5.0, Path("b"): 7.0}.__getitem__)
    with pytest.raises(SystemExit, match="1 of 2 cases are not the cases"):
        rd.check_numbers(cases, {21: 5.0, 22: 7.0}, lambda _: 5.0)


def test_a_core_under_1_ml_is_compared_by_the_whole_tumor_as_in_d149(tmp_path: Path) -> None:
    x, y, z = np.argwhere(left_frontal() == 1).min(0)
    small = np.zeros((240, 240, 155), dtype=np.uint8)
    small[x - 5 : x + 15, y - 5 : y + 15, z - 5 : z + 15] = 2  # whole tumor 8 mL
    small[x : x + 9, y : y + 10, z : z + 10] = 3  # core 0.9 mL ...
    small[x, y : y + 10, z : z + 10] = 1  # ... with both core labels
    exact = small.copy()
    exact[x + 9, y : y + 10, z : z + 10] = 3  # core 1 mL: not under the limit, so the core counts
    cases = [
        ev.Case(27, save_nifti(tmp_path / "small.nii.gz", small)),
        ev.Case(28, save_nifti(tmp_path / "exact.nii.gz", exact)),
    ]
    atlas = load_atlas()
    reference = {c.number: ev.measure(c, atlas).core.volume_ml for c in cases}
    assert reference == {27: 8.0, 28: 1.0}  # what eval_cgvm.py writes as core_volume_ml
    rd.check_numbers(cases, reference)
    for wrong in ({27: 0.9, 28: 1.0}, {27: 8.02, 28: 1.0}, {27: 8.0, 28: 8.0}):
        with pytest.raises(SystemExit, match="1 of 2 cases are not the cases"):
            rd.check_numbers(cases, wrong)


def test_the_reference_holds_exactly_the_test_split() -> None:
    assert sorted(rd.reference_volumes()) == list(range(21, 121))


def test_pituitary_cases_are_found_under_both_file_names(tmp_path: Path) -> None:
    table = tmp_path / "cases.csv"
    with table.open("w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["case", "split", "tumor_type"])
        out.writerows([["PIT_1", "test", "pituitary"], ["PIT_2", "test", "pituitary"],
                       ["PIT_3", "trainval", "pituitary"], ["G", "test", "glioma"]])  # fmt: skip
    for name in ("PIT_1.nii.gz", "PIT_1_0000.nii.gz", "2_tumour.nii.gz", "2_T1.nii.gz"):
        (tmp_path / name).touch()
    found = rd.pituitary_cases(tmp_path, table, trial=True)
    assert [(c.name, c.path.name) for c in found] == [
        ("PIT_1", "PIT_1.nii.gz"),
        ("PIT_2", "2_tumour.nii.gz"),
    ]
    with pytest.raises(SystemExit, match="2 of 28"):
        rd.pituitary_cases(tmp_path, table, trial=False)


def test_saved_results_hold_no_text_and_are_continued(
    brats: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rd, "RESULTS", tmp_path / "results")
    row, _ = run(brats, FakeModel(reply(["The tumor is in the right hemisphere."], ["A tumor."])))
    about = {"masks": "ground-truth", "trial": True}
    rd.save("t", [row], about)
    files = sorted((tmp_path / "results").iterdir())
    assert [f.name for f in files] == ["t.csv", "t.json", "t.md"]
    assert not any("right hemisphere" in f.read_text(encoding="utf-8") for f in files)
    assert "this is not a result" in files[2].read_text(encoding="utf-8")
    assert rd.load("t", about) == {"brats_021": json.loads(json.dumps(row))}
    with pytest.raises(SystemExit, match="other settings"):
        rd.load("t", {**about, "trial": False})


def test_a_full_run_needs_both_groups() -> None:
    with pytest.raises(SystemExit):
        rd.arguments(["--masks", "ground-truth", "--brats", "x"])
    assert rd.arguments(["--masks", "ground-truth", "--brats", "x", "--trial"]).trial


def test_a_kept_outline_keeps_where_the_scan_lies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D240: without it the checker would judge a tilted scan where it does not lie."""
    monkeypatch.setattr(rd, "RAW", tmp_path)
    case = rd.Case("GLI_1", "brats", tmp_path)
    placement = Placement(((1, 0, 0, 2.5), (0, 1, 0, 0), (0, 0, 1, 0)), (6.0, 12.0, 12.0))
    target = rd.cache_file(case, "cpu")
    target.parent.mkdir()
    finding = Finding(
        is_brain_mri=True,
        label=TumorLabel.GLIOMA,
        confidence=0.9,
        hemisphere=Hemisphere.CANNOT_VERIFY,
        regions=(),
        volume_ml=1.0,
    )
    kept: dict[str, Any] = {
        "labels": np.ones((10, 10, 10), dtype=np.uint8),
        "affine": np.eye(4),
        "known": True,
        "t2_unusable": False,
        "finding": finding.model_dump_json(),
        "seconds": 1.0,
    }
    location = json.dumps({"placement": placement.as_json(), "misplaced": True})
    np.savez_compressed(target, **kept, location=location)
    mask = rd.from_models(case, "cpu", 0.7).mask
    assert (mask.placement, mask.misplaced) == (placement, True)

    np.savez_compressed(target, **kept)  # an outline kept before D240
    mask = rd.from_models(case, "cpu", 0.7).mask
    assert (mask.placement, mask.misplaced) == (None, False)
