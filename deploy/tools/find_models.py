"""Finds the model folders under one folder and checks every file against the manifests.

    uv run python ../deploy/tools/find_models.py <folder> [--env <file>]     (from backend/)

Files are recognised by their SHA-256, so it does not matter how the zip was packed or what its folders
are called. Prints one line for each part. With --env, the settings that name the folders are written to
that file (one NAME=path per line). Exit code 1 if anything is missing or damaged.
"""

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.inference.real2d import manifest as two_d
from app.inference.real3d import manifest as three_d

EMBED_MODEL = "nomic-embed-text"


def _files(spec: object, *names: str) -> list:  # type: ignore[type-arg]
    found: list = []  # type: ignore[type-arg]
    for name in names:
        value = getattr(spec, name)
        found += list(value) if isinstance(value, tuple) else [value] if value else []
    return found


# setting, name in the hand-over list, the files of that folder
PARTS = [
    ("GATE2_MODEL_DIR", "gate2", _files(two_d.GATE, "weights", "results")),
    ("CLS4_MODEL_DIR", "cls4", _files(two_d.CLASSIFIER, "weights", "results")),
    ("SEG2D_MODEL_PATH", "seg2d", _files(two_d.SEGMENTER, "weights")),
    (
        "CLS2D_CROP_MODEL_DIR",
        "cls2d_crop",
        _files(two_d.CROP_CLASSIFIER, "weights", "results"),
    ),
    (
        "SEG3D_MODEL_DIR",
        "nnunet3d",
        _files(three_d.SEGMENTATION, "plans", "dataset", "fingerprint", "folds"),
    ),
    (
        "CLS3D_MODEL_DIR",
        "cls3d_tumoronly",
        _files(three_d.CLASSIFIER, "weights", "results", "calibration"),
    ),
    (
        "HDBET_MODEL_DIR",
        "hdbet",
        _files(three_d.BRAIN_MASK, "plans", "dataset", "fingerprint", "weights"),
    ),
]


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def find_part(
    candidates: Sequence[Path], files: Sequence
) -> tuple[Path | None, list[str]]:  # type: ignore[type-arg]
    """(the folder that holds every file unchanged, what is wrong with the best one)."""
    tails = {f.relative: Path(f.relative).parts for f in files}
    folders = {
        path.parents[len(tails[f.relative]) - 1]
        for f in files
        for path in candidates
        if path.parts[-len(tails[f.relative]) :] == tails[f.relative]
    }
    best: list[str] | None = None
    for folder in sorted(folders):
        problems = []
        for f in files:
            path = folder / f.relative
            if not path.is_file():
                problems.append(f"{f.relative} is missing")
            elif sha256(path) != f.sha256:
                problems.append(f"{f.relative} is damaged or another version")
        if not problems:
            return folder, []
        if best is None or len(problems) < len(best):
            best = problems
    return None, best or ["not found"]


def find_library(candidates: Sequence[Path]) -> tuple[Path | None, list[str]]:
    from app.rag.search import IndexMismatchError, VectorFile, read_chunks

    problems = ["chunks.jsonl and vectors.npz not found in one folder"]
    for chunks_file in (p for p in candidates if p.name == "chunks.jsonl"):
        vectors = chunks_file.with_name("vectors.npz")
        if not vectors.is_file():
            continue
        try:
            chunks = read_chunks(chunks_file)
            VectorFile(vectors, chunks, chunks_file, EMBED_MODEL)
        except (
            IndexMismatchError,
            json.JSONDecodeError,
            KeyError,
            UnicodeDecodeError,
        ) as exc:
            problems = [str(exc) or type(exc).__name__]
            continue
        return chunks_file.parent, []
    return None, problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--env", type=Path)
    args = parser.parse_args(argv)
    root = args.folder.resolve()
    candidates = [p for p in root.rglob("*") if p.is_file()] if root.is_dir() else []
    lines, failed = [], False
    for setting, name, files in PARTS:
        folder, problems = find_part(candidates, files)
        failed |= _say(name, len(files), folder, problems)
        if folder is not None:
            # SEG2D_MODEL_PATH names the file itself.
            path = (
                folder / files[0].relative if setting == "SEG2D_MODEL_PATH" else folder
            )
            lines.append(f"{setting}={path}")
    folder, problems = find_library(candidates)
    failed |= _say("RAG library", 2, folder, problems)
    if folder is not None:
        lines.append(f"RAG_INDEX_DIR={folder}")
    if args.env is not None and not failed:
        args.env.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return int(failed)


def _say(name: str, count: int, folder: Path | None, problems: list[str]) -> bool:
    if folder is not None:
        print(f"  OK       {name:16} {count} files checked")
        return False
    print(f"  PROBLEM  {name:16} {'; '.join(problems)}")
    return True


if __name__ == "__main__":
    raise SystemExit(main())
