"""The helpers of deploy/ (D256): settings written to .env, and the check of the model folders."""

import hashlib
import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest
from dotenv import dotenv_values

from app.core.config import REPO_ROOT, Settings
from app.rag.search import write_vectors

EXAMPLE = REPO_ROOT / ".env.example"


def tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / f"deploy/tools/{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


set_env = tool("set_env")
find_models = tool("find_models")


@pytest.mark.parametrize(
    "value",
    ["plain", "", "a b", "it's", 'say "x"', "back\\slash", "$HOME $x", "#no", "a=b", "x'\\'y"],
)
def test_any_password_is_read_back_as_it_was(tmp_path: Path, value: str) -> None:
    text = set_env.put("BEFORE=1\nSMTP_PASSWORD=old\nAFTER=2\n", "SMTP_PASSWORD", value)
    file = tmp_path / ".env"
    file.write_text(text, encoding="utf-8")
    assert dotenv_values(file) == {"BEFORE": "1", "SMTP_PASSWORD": value, "AFTER": "2"}


@pytest.mark.parametrize("value", ["a\nAPP_ENV=development", "a${HOME}"])
def test_a_setting_that_would_be_read_differently_is_refused(value: str) -> None:
    with pytest.raises(SystemExit):
        set_env.put("", "NAME", value)


def test_new_keys_make_a_file_the_app_accepts_and_a_second_run_keeps_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = set_env.new_keys(EXAMPLE.read_text(encoding="utf-8"))
    assert "change-me" not in re.sub(r"^#.*$", "", text, flags=re.MULTILINE)
    assert set_env.new_keys(text) == text
    assert set_env.new_keys(EXAMPLE.read_text(encoding="utf-8")) != text
    file = tmp_path / ".env"
    file.write_text(text, encoding="utf-8")
    for name in dotenv_values(file):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=file)
    password = dotenv_values(file)["POSTGRES_PASSWORD"]
    assert password and f":{password}@127.0.0.1" in str(settings.database_url)


def test_a_key_that_is_there_is_never_replaced() -> None:
    text = EXAMPLE.read_text(encoding="utf-8").replace("change-me-master-key", "mine")
    assert set_env.current(set_env.new_keys(text), "MASTER_KEY") == "mine"


def part(folder: Path, files: dict[str, bytes]) -> list[SimpleNamespace]:
    for name, data in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    return [
        SimpleNamespace(relative=name, sha256=hashlib.sha256(data).hexdigest())
        for name, data in files.items()
    ]


def files_in(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


def test_a_model_is_found_wherever_the_zip_put_it(tmp_path: Path) -> None:
    # Two models with the same file names: the content decides.
    first = part(tmp_path / "x/one", {"fold0/model.pt": b"1", "results.json": b"{}"})
    second = part(tmp_path / "x/deep/er/two", {"fold0/model.pt": b"2", "results.json": b"{}"})
    found = files_in(tmp_path)
    assert find_models.find_part(found, first) == (tmp_path / "x/one", [])
    assert find_models.find_part(found, second) == (tmp_path / "x/deep/er/two", [])


def test_a_damaged_or_missing_file_is_named(tmp_path: Path) -> None:
    files = part(tmp_path / "m", {"fold0/model.pt": b"1", "results.json": b"{}"})
    (tmp_path / "m/fold0/model.pt").write_bytes(b"broken")
    assert find_models.find_part(files_in(tmp_path), files) == (
        None,
        ["fold0/model.pt is damaged or another version"],
    )
    (tmp_path / "m/fold0/model.pt").unlink()
    assert find_models.find_part(files_in(tmp_path), files)[1] == ["fold0/model.pt is missing"]
    assert find_models.find_part([], files) == (None, ["not found"])


def test_the_library_must_belong_together(tmp_path: Path) -> None:
    chunks = tmp_path / "rag/chunks.jsonl"
    chunks.parent.mkdir()
    chunks.write_text(json.dumps({"id": "c1", "topic": "t", "text": "x"}) + "\n", "utf-8")
    vectors = tmp_path / "rag/vectors.npz"
    write_vectors(vectors, ["c1"], np.ones((1, 4)).tolist(), "nomic-embed-text", chunks)
    assert find_models.find_library(files_in(tmp_path)) == (tmp_path / "rag", [])
    chunks.write_text(json.dumps({"id": "c1", "topic": "t", "text": "y"}) + "\n", "utf-8")
    folder, problems = find_models.find_library(files_in(tmp_path))
    assert folder is None and "another chunks.jsonl" in problems[0]


def test_the_runbook_names_the_addresses_the_app_uses(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    runbook = (REPO_ROOT / "deploy/RUNBOOK.md").read_text(encoding="utf-8")
    monkeypatch.setenv("FRONTEND_ORIGIN", "https://neuroscanai.space")
    assert f"`{Settings(_env_file=None).google_callback}`" in runbook
    for page in ("about", "privacy"):
        assert f"`https://neuroscanai.space/{page}`" in runbook
        assert (REPO_ROOT / f"frontend/app/(notice)/{page}/page.tsx").is_file()
