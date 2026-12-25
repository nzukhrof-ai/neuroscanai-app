"""GET /evaluations and the check of the Research page's results file (D128, D219, D220)."""

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.benchmarks import FILE_BROKEN
from app.core.config import DEFAULT_BENCHMARKS_FILE, REPO_ROOT, Settings
from app.inference.real2d import manifest as two_d
from app.inference.real3d import manifest as three_d
from app.models import User, UserRole
from app.schemas.benchmarks import LABEL, BenchmarkFile, BenchmarkResult
from app.services.benchmarks import load_benchmarks
from tests.conftest import ApiFactory
from tests.helpers import turn_on_2fa
from tests.test_scan_files_api import sign_in

REAL_FILE = REPO_ROOT / DEFAULT_BENCHMARKS_FILE
EVALUATION = REPO_ROOT / "ml" / "evaluation"


def researcher(api: TestClient, db: Session) -> User:
    user = sign_in(api, db)
    user.role = UserRole.RESEARCHER
    db.commit()
    return user


def good() -> dict[str, Any]:
    return {
        "schema_version": 2,
        "title": "The models",
        "recorded_on": "2026-12-15",
        "metric_definitions": {"missed_tumor": "Missed.", "ece": "Calibration."},
        "cards": [
            {
                "id": "a",
                "name": "Tumor type",
                "model": "Model A",
                "does": "Names the type.",
                "trained_on": "A set, 100 images",
                "used_for": "2D images",
                "model_files": [{"file": "model.pt", "sha256": "ab" * 32}],
            }
        ],
        "results": [
            {
                "id": "a-test",
                "card": "a",
                "test": "Test",
                "data": "Test set",
                "n_cases": 10,
                "unit": "images",
                "n_per_class": {"glioma": 4, "meningioma": 6},
                "metrics": {
                    "missed_tumor": {"value": 0.1, "count": 1, "total": 10},
                    "ece": {"value": 0.03},
                },
                "evaluated_on": "2026-12-14",
                "source": "results.json",
            }
        ],
    }


def client_with(make_api: ApiFactory, tmp_path: Path, content: str | None) -> TestClient:
    path = tmp_path / "results.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    return make_api(benchmarks_file=path)


# ---------------------------------------------------------------- the committed file


@pytest.fixture(scope="module")
def results() -> dict[str, BenchmarkResult]:
    data = load_benchmarks(REAL_FILE)
    assert data is not None
    return {result.id: result for result in data.results}


def source(path: str) -> Any:
    return json.loads((EVALUATION / path).read_text(encoding="utf-8"))


def test_the_model_files_are_exactly_the_ones_the_app_loads() -> None:
    data = load_benchmarks(REAL_FILE)
    assert data is not None
    listed = {f.sha256 for card in data.cards for f in card.model_files}
    parts_2d = (two_d.GATE, two_d.CLASSIFIER, two_d.SEGMENTER, two_d.CROP_CLASSIFIER)
    used = {f.sha256 for spec in parts_2d for f in (*spec.weights, spec.results) if f is not None}
    seg, cls = three_d.SEGMENTATION, three_d.CLASSIFIER
    used |= {f.sha256 for f in (seg.plans, seg.dataset, seg.fingerprint, *seg.folds)}
    used |= {f.sha256 for f in (cls.weights, cls.results, cls.calibration)}
    assert listed == used


def test_every_named_source_is_in_the_repository(results: dict[str, BenchmarkResult]) -> None:
    named = [r.source for r in results.values() if r.source.startswith("ml/")]
    assert len(named) >= 12
    assert all((REPO_ROOT / name).is_file() for name in named)


def test_the_figures_are_those_of_the_source_files(results: dict[str, BenchmarkResult]) -> None:
    """Read from the files again, so a figure typed wrong or a replaced file is noticed."""

    def value(result: str, metric: Any) -> float:
        return results[result].metrics[metric].value

    def same(result: str, metric: Any, original: float) -> None:
        assert value(result, metric) == pytest.approx(original, abs=0.00006), (result, metric)

    crop = source("cls2d_crop/results/results_cls2d_crop.json")
    for name in ("cheng", "brisc"):
        original = crop[name]["seg_mask"]["balanced_accuracy"]
        same(f"type-2d-{name}", "balanced_accuracy", original)
    cross = source("cls2d_crop/results/results_crossdomain2d.json")
    whole = source("cls2d_crop/results/results_cls3d_from2d_wholeimage_baseline.json")
    same("type-2d-stripped-expert", "balanced_accuracy", cross["crop_expert"]["balanced_accuracy"])
    same("type-2d-stripped-app", "balanced_accuracy", cross["crop_seg"]["balanced_accuracy"])
    same("type-2d-stripped-whole", "balanced_accuracy", whole["balanced_accuracy_3class"])
    for name in ("expert", "app", "whole"):  # not a kind of image the app accepts (D188)
        assert results[f"type-2d-stripped-{name}"].in_app is False

    outline = source("seg2d/results/results_seg2d.json")["test_without_copies_of_train"]
    same("outline-2d-brisc", "dice", outline["dice_mean"])
    assert results["outline-2d-brisc"].n_cases == 543

    for fold in (0, 1):
        summary = source(f"seg3d/results/summary_fold{fold}.json")
        same(f"outline-3d-fold{fold}", "dice_whole_tumor", summary["mean"]["(1, 2)"]["Dice"])
        same(f"outline-3d-fold{fold}", "dice_tumor_core", summary["mean"]["1"]["Dice"])
        assert results[f"outline-3d-fold{fold}"].n_cases == len(summary["metric_per_case"])

    calibration = source("cls3d/results/calibration_cls3d.json")
    test_3d = source("cls3d/results/results_cls3d.json")
    same("type-3d-test", "balanced_accuracy", test_3d["test_balanced_accuracy"])
    same("type-3d-test", "accuracy", calibration["test_after"]["accuracy"])
    same("type-3d-calibration", "ece_before", calibration["test_before"]["ece"])
    same("type-3d-calibration", "ece", calibration["test_after"]["ece"])

    planted = (EVALUATION / "cgvm/results/summary_test.txt").read_text(encoding="utf-8")
    for metric, count, total in (("mistakes_caught", 863, 893), ("correct_flagged", 2, 639)):
        shown = results["check-planted"].metrics[metric]  # type: ignore[index]
        assert (shown.count, shown.total) == (count, total)
        assert re.search(rf"\b{count}\b.*\b{total}\b", planted), metric

    cases = source("cgvm/results/raw_drafts_ground_truth.json")["cases"]
    drafts = results["drafts"]
    assert drafts.n_cases == len(cases) == 128
    total = sum(case["raw_claims"] for case in cases)
    assert (drafts.metrics["claims_contradicted"].count, total) == (0, 789)
    assert drafts.metrics["claims_contradicted"].total == total

    claims = (EVALUATION / "claims/results_test_frozen.txt").read_text(encoding="utf-8")
    p, r, f1 = (f"{100 * value('claims-test', m):.1f}%" for m in ("precision", "recall", "f1"))
    assert f"all types          P  {p}  R  {r}  F1  {f1}" in claims


# ---------------------------------------------------------------- who may read it


@pytest.mark.parametrize("role", [UserRole.RESEARCHER, UserRole.ADMIN])
def test_researchers_and_admins_get_the_results(
    make_api: ApiFactory, db: Session, settings: Settings, role: UserRole
) -> None:
    client = make_api()
    user = sign_in(client, db)
    turn_on_2fa(db, settings, user)  # an admin has it on
    user.role = role
    db.commit()
    response = client.get("/evaluations")
    assert response.status_code == 200
    body = response.json()
    assert (body["available"], body["label"]) == (True, LABEL)
    cards = {card["id"] for card in body["cards"]}
    assert {result["card"] for result in body["results"]} == cards


def test_clinicians_are_refused(make_api: ApiFactory, db: Session) -> None:
    client = make_api()
    sign_in(client, db)
    response = client.get("/evaluations")
    assert response.status_code == 403
    assert list(response.json()) == ["detail"]


def test_signed_out_gets_401(make_api: ApiFactory, tmp_path: Path) -> None:
    client = client_with(make_api, tmp_path, json.dumps(good()))
    assert client.get("/evaluations").status_code == 401


def test_no_file_yet_says_so(make_api: ApiFactory, db: Session, tmp_path: Path) -> None:
    client = client_with(make_api, tmp_path, None)
    researcher(client, db)
    body = client.get("/evaluations").json()
    assert body["available"] is False
    assert body["results"] == [] and body["cards"] == []


# ---------------------------------------------------------------- the strict check


def _changed(path: list[Any], value: Any) -> dict[str, Any]:
    data = copy.deepcopy(good())
    target: Any = data
    for key in path[:-1]:
        target = target[key]
    if value is _DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return data


_DELETE = object()
_RESULT: list[Any] = ["results", 0]
_CARD: list[Any] = ["cards", 0]

BAD: dict[str, tuple[list[Any], Any]] = {
    "other version": (["schema_version"], 1),
    "unknown field": (["extra"], 1),
    "date in the future": (["recorded_on"], "2999-01-01"),
    "metric without definition": (["metric_definitions", "ece"], _DELETE),
    "evaluation date left out": ([*_RESULT, "evaluated_on"], _DELETE),
    "evaluated after recording": ([*_RESULT, "evaluated_on"], "2026-12-16"),
    "no source": ([*_RESULT, "source"], _DELETE),
    "no data": ([*_RESULT, "data"], " "),
    "no cases": ([*_RESULT, "n_cases"], 0),
    "cases as text": ([*_RESULT, "n_cases"], "10"),
    "classes do not add up": ([*_RESULT, "n_per_class", "glioma"], 5),
    "unknown metric": ([*_RESULT, "metrics", "auc"], {"value": 0.9}),
    "share over 1": ([*_RESULT, "metrics", "ece", "value"], 1.2),
    "metric as text": ([*_RESULT, "metrics", "ece", "value"], "0.9"),
    "count does not fit": ([*_RESULT, "metrics", "missed_tumor", "count"], 2),
    "count without total": ([*_RESULT, "metrics", "missed_tumor", "total"], _DELETE),
    "no such card": ([*_RESULT, "card"], "b"),
    "card without training data": ([*_CARD, "trained_on"], _DELETE),
    "a checksum that is not SHA-256": ([*_CARD, "model_files", 0, "sha256"], "abc"),
}


def test_the_example_passes() -> None:
    BenchmarkFile.model_validate_json(json.dumps(good()))


@pytest.mark.parametrize("case", BAD.keys())
def test_a_file_that_fails_any_check_is_refused_whole(case: str) -> None:
    path, value = BAD[case]
    with pytest.raises(ValidationError):
        BenchmarkFile.model_validate_json(json.dumps(_changed(path, value)))


@pytest.mark.parametrize("part", ["cards", "results"])
def test_the_same_id_twice_is_refused(part: str) -> None:
    data = good()
    data[part].append(copy.deepcopy(data[part][0]))
    with pytest.raises(ValidationError):
        BenchmarkFile.model_validate_json(json.dumps(data))


@pytest.mark.parametrize("content", ["{not json", json.dumps(_changed(["title"], ""))])
def test_a_broken_file_is_an_error_not_an_empty_page(
    make_api: ApiFactory, db: Session, tmp_path: Path, content: str
) -> None:
    client = client_with(make_api, tmp_path, content)
    researcher(client, db)
    response = client.get("/evaluations")
    assert response.status_code == 500
    assert response.json() == {"detail": FILE_BROKEN}
