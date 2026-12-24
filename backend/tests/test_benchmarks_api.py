"""GET /evaluations and the check of the benchmark results file (D128, D159)."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.benchmarks import FILE_BROKEN
from app.core.config import DEFAULT_BENCHMARKS_FILE, REPO_ROOT
from app.inference.real2d import manifest
from app.schemas.benchmarks import OFFLINE_LABEL, BenchmarkFile
from app.services.benchmarks import load_benchmarks
from tests.conftest import ApiFactory
from tests.test_scan_files_api import sign_in

REAL_FILE = REPO_ROOT / DEFAULT_BENCHMARKS_FILE


def good() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "title": "Offline evaluation",
        "label": OFFLINE_LABEL,
        "recorded_on": "2026-12-15",
        "source": "notes",
        "metric_definitions": {"balanced_accuracy": "Mean recall.", "ece": "Calibration."},
        "results": [
            {
                "id": "cls-test",
                "task": "2D tumor type",
                "model": "Model A",
                "selected": True,
                "dataset": "Test set",
                "n_cases": 10,
                "n_per_class": {"glioma": 4, "meningioma": 6},
                "metrics": {"balanced_accuracy": 0.9, "ece": 0.03},
                "evaluated_on": "2026-12-14",
                "evaluated_in": "notebook 1",
                "model_files": [{"file": "model.pt", "sha256": "ab" * 32}],
            }
        ],
        "limitations": ["Not the model in the app."],
    }


def client_with(make_api: ApiFactory, tmp_path: Path, content: str | None) -> TestClient:
    path = tmp_path / "results.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    return make_api(benchmarks_file=path)


def test_the_committed_file_shows_the_2d_models_the_app_runs(
    make_api: ApiFactory, db: Session
) -> None:
    # D159: back with the real models (D130), and its files are exactly the ones the app loads.
    data = load_benchmarks(REAL_FILE)
    assert data is not None
    assert all(result.selected for result in data.results)
    assert manifest.GATE.results and manifest.CLASSIFIER.results
    expected = {
        f"{folder}/{item.relative}": item.sha256
        for folder, spec in (("gate2", manifest.GATE), ("cls4", manifest.CLASSIFIER))
        for item in (*spec.weights, spec.results)
        if item is not None
    }
    for result in data.results:
        listed = {entry.file: entry.sha256 for entry in result.model_files}
        assert listed.items() <= expected.items(), result.id
        evaluated = manifest.GATE if result.id.startswith("gate2") else manifest.CLASSIFIER
        assert result.evaluated_on.isoformat() == evaluated.evaluated_on
        assert result.evaluated_in == evaluated.evaluated_in
        assert len(listed) == len(evaluated.weights) + 1  # every weights file and the results
    figures = {r.id: (r.n_cases, r.metrics) for r in data.results}
    assert figures["gate2-brain-accepted"] == (1351, {"accept_rate": 0.9919})
    assert figures["gate2-unseen-refused"] == (2556, {"reject_rate": 0.9984})
    assert figures["cls4-cheng-test"][0] == 645
    assert figures["cls4-cheng-test"][1]["balanced_accuracy"] == 0.9942
    assert figures["cls4-brisc-test"][0] == 454
    assert figures["cls4-brisc-test"][1]["missed_tumor"] == 0.0508
    assert figures["cls4-ixi-healthy"] == (351, {"no_tumor_recall": 1.0, "ece": 0.0116})

    client = make_api()
    sign_in(client, db)
    body = client.get("/evaluations").json()
    assert body["available"] is True
    assert len(body["results"]) == 5


def test_every_result_carries_model_dataset_cases_date_and_label(
    make_api: ApiFactory, db: Session, tmp_path: Path
) -> None:
    client = client_with(make_api, tmp_path, json.dumps(good()))
    sign_in(client, db)
    response = client.get("/evaluations")
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True
    assert "source" not in body
    [result] = body["results"]
    assert result["model"] == "Model A"
    assert result["dataset"] == "Test set"
    assert result["n_cases"] == 10
    assert result["recorded_on"] == "2026-12-15"
    assert result["evaluated_on"] == "2026-12-14"
    assert result["model_files"] == [{"file": "model.pt", "sha256": "ab" * 32}]
    # The owner's wording, with this figure's date and notebook (D159).
    assert result["label"] == (
        "Offline evaluation on held-out test sets (14 Dec 2026, notebook 1). The app runs the "
        "model files produced by that run; their SHA-256 is shown."
    )
    assert body["label"] == OFFLINE_LABEL
    assert body["limitations"] == ["Not the model in the app."]


def test_no_file_yet_says_so(make_api: ApiFactory, db: Session, tmp_path: Path) -> None:
    client = client_with(make_api, tmp_path, None)
    sign_in(client, db)
    body = client.get("/evaluations").json()
    assert body["available"] is False
    assert body["results"] == [] and body["limitations"] == []


def test_signed_out_gets_401(make_api: ApiFactory, tmp_path: Path) -> None:
    client = client_with(make_api, tmp_path, json.dumps(good()))
    assert client.get("/evaluations").status_code == 401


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

BAD: dict[str, tuple[list[Any], Any]] = {
    "other label": (["label"], "Offline results"),
    "the old label": (["label"], "Offline evaluation on Kaggle, not the model running in this app"),
    "no evaluation date": (["results", 0, "evaluated_on"], _DELETE),
    "evaluated after recording": (["results", 0, "evaluated_on"], "2026-12-16"),
    "a chosen model without files": (["results", 0, "model_files"], []),
    "a checksum that is not SHA-256": (["results", 0, "model_files", 0, "sha256"], "abc"),
    "no label": (["label"], _DELETE),
    "unknown field": (["extra"], 1),
    "unknown metric": (["results", 0, "metrics", "auc"], 0.9),
    "metric over 1": (["results", 0, "metrics", "balanced_accuracy"], 1.2),
    "metric as text": (["results", 0, "metrics", "balanced_accuracy"], "0.9"),
    "no cases": (["results", 0, "n_cases"], 0),
    "cases as text": (["results", 0, "n_cases"], "10"),
    "classes do not add up": (["results", 0, "n_per_class", "glioma"], 5),
    "no model": (["results", 0, "model"], " "),
    "no dataset": (["results", 0, "dataset"], _DELETE),
    "metric without definition": (["metric_definitions", "ece"], _DELETE),
    "date in the future": (["recorded_on"], "2999-01-01"),
    "no limitations": (["limitations"], []),
    "other version": (["schema_version"], 2),
}


@pytest.mark.parametrize("case", BAD.keys())
def test_a_file_that_fails_any_check_is_refused_whole(case: str) -> None:
    path, value = BAD[case]
    with pytest.raises(ValidationError):
        BenchmarkFile.model_validate_json(json.dumps(_changed(path, value)))


def test_two_results_with_one_id_are_refused() -> None:
    data = good()
    data["results"].append(copy.deepcopy(data["results"][0]))
    with pytest.raises(ValidationError):
        BenchmarkFile.model_validate_json(json.dumps(data))


@pytest.mark.parametrize("content", ["{not json", json.dumps(_changed(["label"], "x"))])
def test_a_broken_file_is_an_error_not_an_empty_page(
    make_api: ApiFactory, db: Session, tmp_path: Path, content: str
) -> None:
    client = client_with(make_api, tmp_path, content)
    sign_in(client, db)
    response = client.get("/evaluations")
    assert response.status_code == 500
    assert response.json() == {"detail": FILE_BROKEN}
