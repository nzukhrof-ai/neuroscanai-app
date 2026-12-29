"""Packs the models and the RAG library into one zip for the server. Run it on the laptop, from backend/:

    uv run python ../deploy/tools/make_models_zip.py D:\\neuroscan_models.zip

Takes the folders from your .env and only the files the app needs, checks each against the manifests, and
writes a zip that deploy/setup_server.sh understands. The zip holds text of the papers in the library: share
its link with nobody and remove the link after the event. It never goes into the repository.
"""

import argparse
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.core.config import REPO_ROOT, Settings
from dotenv import dotenv_values
from find_models import PARTS, find_library, find_part


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("zip", type=Path)
    target = parser.parse_args().zip.resolve()
    if target.exists():
        sys.exit(f"{target} exists already. Choose another name, or delete it first.")
    if target.is_relative_to(REPO_ROOT):
        sys.exit("Choose a place outside the repository.")
    # Only the folders are needed, so a mistake in another line of .env does not matter here.
    settings = dotenv_values(REPO_ROOT / ".env")
    index = settings.get("RAG_INDEX_DIR")
    rag = REPO_ROOT / index if index else Settings.model_fields["rag_index_dir"].default
    todo: list[tuple[Path, str]] = []
    for setting, name, files in PARTS:
        value = settings.get(setting)
        if not value:
            sys.exit(f"{setting} is empty in .env")
        folder = Path(value)
        if setting == "SEG2D_MODEL_PATH":
            folder = folder.parent
        found, problems = find_part([folder / f.relative for f in files], files)
        if found is None:
            sys.exit(f"{name}: {'; '.join(problems)}")
        todo += [(folder / f.relative, f"{name}/{f.relative}") for f in files]
        print(f"  OK  {name}")
    library, problems = find_library([rag / "chunks.jsonl"])
    if library is None:
        sys.exit(f"RAG library: {'; '.join(problems)}")
    todo += [
        (library / name, f"rag/{name}") for name in ("chunks.jsonl", "vectors.npz")
    ]
    print("  OK  rag")
    # Weights hardly shrink, so they are stored as they are: faster to pack and to unpack.
    with zipfile.ZipFile(target, "x", zipfile.ZIP_STORED) as out:
        for path, name in todo:
            out.write(path, name)
    print(f"{target}  {target.stat().st_size / 1e9:.2f} GB, {len(todo)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
