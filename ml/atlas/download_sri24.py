"""Download the SRI24 atlas files the region map is built from, and check every file's SHA-256.

Source: the SRI24 atlas (Rohlfing et al. 2010, CC-BY-SA), as packaged in the neuroconductor/sri24
GitHub repository, pinned to one commit. The official release on NITRC sits behind a licence page
and a bot check, so it cannot be fetched by a script (D137). The files go to ml/atlas/raw/, which
is git-ignored; only the built 12-region map is committed (backend/app/cgvm/atlas/).

Run from the repository root:
    uv run --project backend python ml/atlas/download_sri24.py
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

COMMIT = "222b69cf39ca98fb9c583f069c6173bf0ac98ed1"
BASE_URL = (
    f"https://raw.githubusercontent.com/neuroconductor/sri24/{COMMIT}/inst/extdata/"
)
RAW_DIR = Path(__file__).resolve().parent / "raw"
TIMEOUT_S = 120
MAX_BYTES = (
    20 * 1024 * 1024
)  # every file is well under 1 MB; anything bigger is not the atlas

# name -> SHA-256 of the file at COMMIT
FILES: dict[str, str] = {
    "LPBA40-labels.txt": "4928dd7b3a583fadd8c0d69f2ef4541120fe913f45edb320d609f4254b8ea64a",
    "SRI24-tzo116plus.txt": "a6b61737d0a51ecf6f64eb893bf1c87b1edf8f19e3bf8a4fbe8eda9c10b09e7e",
    "lpba40.nii.gz": "7b792a027aca22b551544f916b568d7af3b5ff914f241fa72b00a780a299f92b",
    "tzo116plus.nii.gz": "bead1f52c868f4fc9824d0118287c4336888ab04e3aad8c12d9310ff51e373d2",
    "tissues.nii.gz": "722329ec4c1f9996d2d9e0353b3068a75f50b2d542c41e0ff20cd403013cb387",
    "suptent.nii.gz": "6c9982a2d9fc59ea533bdce67cfc9d6a4634f9472ed78f563e7d5ecb7c83d957",
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(name: str) -> bytes:
    url = BASE_URL + name
    if not url.startswith("https://"):  # fixed URL; guards the urlopen call below
        raise ValueError(url)
    with urllib.request.urlopen(url, timeout=TIMEOUT_S) as response:
        data: bytes = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(f"{name}: larger than {MAX_BYTES} bytes")
    return data


def main() -> int:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    failed = 0
    for name, expected in FILES.items():
        target = RAW_DIR / name
        if target.exists() and sha256(target.read_bytes()) == expected:
            print(f"ok (already here)  {name}")
            continue
        data = fetch(name)
        if sha256(data) != expected:
            print(f"WRONG CHECKSUM     {name}: not saved")
            failed += 1
            continue
        target.write_bytes(data)
        print(f"ok                 {name}")
    if failed:
        print(f"{failed} file(s) failed the checksum. Nothing was built.")
        return 1
    print(f"All {len(FILES)} files in {RAW_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
