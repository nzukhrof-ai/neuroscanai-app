"""report.schema.json says the same as the contract, and the script that uses it."""

import json
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from app.reports import check_report
from app.reports.contract import Report
from app.reports.mock import MockReportWriter
from tests.test_reports import card

GOOD: dict[str, Any] = {
    "findings": ["A tumor is outlined in the left hemisphere."],
    "impression": ["Review by a qualified specialist is required."],
    "sources": ["guide.md#chunk-1"],
    "model": "rag-1",
}


def contract_accepts(report: Any) -> bool:
    try:
        Report.model_validate_json(json.dumps(report))
    except ValidationError:
        return False
    return True


def without(key: str) -> dict[str, Any]:
    return {k: v for k, v in GOOD.items() if k != key}


def sentence(text: object) -> dict[str, Any]:
    return GOOD | {"findings": [text]}


ACCEPTED: list[Any] = [
    GOOD,
    MockReportWriter().write(card()).report.model_dump(),
    GOOD | {"sources": []},
    GOOD | {"sources": ["a" * 128] * 50},
    GOOD | {"findings": ["a"] * 30, "impression": ["a"] * 10, "model": "m" * 64},
    sentence("a" * 500),
    sentence("\U0001d400" * 500),  # counted as characters, not bytes
    sentence("The outlined volume is 24.1 ml, approx. 24 ml, or ≥ 20 cm³."),
]
REFUSED: list[Any] = [
    *(without(key) for key in GOOD),
    *(GOOD | {key: None} for key in GOOD),
    GOOD | {"checks": {}},
    GOOD | {"findings": []},
    GOOD | {"impression": []},
    GOOD | {"findings": ["a"] * 31},
    GOOD | {"impression": ["a"] * 11},
    GOOD | {"findings": "One sentence."},
    GOOD | {"sources": ["a"] * 51},
    *(GOOD | {"sources": [s]} for s in ("", "a" * 129, "a b", "a\n", "é", 1)),
    *(GOOD | {"model": m} for m in ("", "m" * 65, 1)),
    *(
        sentence(s)
        for s in ("", "a" * 501, " a", "a ", "a\n", "a\tb", f"a{chr(0xA0)}b", f"a{chr(0x202E)}b", 1)
    ),
    sentence("It is on the left. It is large."),
    sentence('It is "large." (It is on the left.)'),
    [GOOD],
    "text",
    None,
]


def test_the_schema_is_valid() -> None:
    schema = json.loads(check_report.SCHEMA_FILE.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)


@pytest.mark.parametrize("report", ACCEPTED)
def test_both_accept(report: Any) -> None:
    assert contract_accepts(report)
    assert list(check_report.problems(report)) == []


@pytest.mark.parametrize("report", REFUSED)
def test_both_refuse(report: Any) -> None:
    assert not contract_accepts(report)
    assert list(check_report.problems(report)) != []


def test_both_refuse_the_same_characters() -> None:
    """Except characters that Unicode has not assigned yet, which only the app refuses."""
    schema = json.loads(check_report.SCHEMA_FILE.read_text(encoding="utf-8"))
    rules = schema["$defs"]["sentence"]["allOf"]
    validator = Draft202012Validator(next(r for r in rules if "invisible" in r["errorMessage"]))
    different = [
        hex(code)
        for code in range(sys.maxunicode + 1)
        if unicodedata.category(char := chr(code)) != "Cn"
        # The private planes hold 130,000 characters of one kind: their edges are enough.
        and not (0xF0010 < code < 0xFFFF0 or 0x100010 < code < 0x10FFF0)
        and validator.is_valid(char) != char.isprintable()
    ]
    assert different == []


def test_the_script_alone(tmp_path: Path) -> None:
    """As a teammate uses it: two files in a folder, without the app."""
    for source in (Path(check_report.__file__), check_report.SCHEMA_FILE):
        shutil.copy(source, tmp_path)
    (tmp_path / "good.json").write_text(json.dumps(GOOD), encoding="utf-8-sig")
    (tmp_path / "bad.json").write_text(json.dumps(sentence("One. Two.")), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")

    def run(*names: str) -> tuple[int, str]:
        done = subprocess.run(  # noqa: S603
            [sys.executable, "check_report.py", *names],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.stderr == ""
        return done.returncode, done.stdout

    assert run("good.json") == (0, "good.json: valid\n")
    code, output = run("good.json", "bad.json")
    assert code == 1
    assert "$.findings[0]: one sentence per item" in output
    assert run("broken.json", "bad.json")[0] == 2
    assert run("missing.json")[0] == 2
    assert run()[0] == 2
