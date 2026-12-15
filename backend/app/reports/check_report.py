"""Check report files against report.schema.json, before a report writer is plugged in.

    python check_report.py my_report.json [more.json ...]

Needs only Python, `pip install jsonschema`, and report.schema.json in the same folder: no app, no
database. Exit code 0: every file is valid. 1: at least one is not. 2: a file could not be read.
"""

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

SCHEMA_FILE = Path(__file__).with_name("report.schema.json")


def problems(report: Any) -> Iterator[str]:
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    errors: list[ValidationError] = list(Draft202012Validator(schema).iter_errors(report))
    for error in sorted(errors, key=lambda e: [str(part) for part in e.absolute_path]):
        # The text rules explain themselves in the schema; a regular expression does not.
        rule = error.schema.get("errorMessage") if isinstance(error.schema, dict) else None
        yield f"{error.json_path}: {rule or error.message}"


def main(names: list[str]) -> int:
    if not names:
        print("Usage: python check_report.py my_report.json [more.json ...]")
        return 2
    code = 0
    for name in names:
        try:
            # utf-8-sig: Windows tools often put a byte order mark first.
            report = json.loads(Path(name).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            print(f"{name}: could not be read as JSON ({exc})")
            code = 2
            continue
        found = list(problems(report))
        print(f"{name}: {'not valid' if found else 'valid'}")
        for problem in found:
            print(f"  {problem}")
        if found:
            code = max(code, 1)
    return code


if __name__ == "__main__":
    # A Windows console may not know every character of a report.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    raise SystemExit(main(sys.argv[1:]))
