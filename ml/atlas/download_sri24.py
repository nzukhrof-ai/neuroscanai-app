"""Download the atlas files the region map and the sella template are built from, and check every
file's SHA-256.

Source: the SRI24 atlas (Rohlfing et al. 2010, CC-BY-SA), as packaged in the neuroconductor/sri24
GitHub repository, pinned to one commit. The official release on NITRC sits behind a licence page
and a bot check, so it cannot be fetched by a script (D137). The files go to ml/atlas/raw/, which
is git-ignored; only the built 12-region map is committed (backend/app/cgvm/atlas/).

Also the MNI ICBM 152 head (2009c, symmetric), which still has its skull (D242), from TemplateFlow's
public storage. Licence: free to use, copy, modify and distribute with its copyright notice.

Run from the repository root:
    uv run --project backend python ml/atlas/download_sri24.py
"""

from __future__ import annotations

import hashlib
import sys
import urllib.parse
import urllib.request
from pathlib import Path

COMMIT = "222b69cf39ca98fb9c583f069c6173bf0ac98ed1"
# The only hosts a file may come from (check_url). The path is pinned to COMMIT in BASE_URL.
ALLOWED_HOSTS = frozenset(
    {"raw.githubusercontent.com", "templateflow.s3.amazonaws.com"}
)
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

# The MNI files: name here -> (name there, SHA-256). That storage has no commits; the checksum pins.
MNI_URL = "https://templateflow.s3.amazonaws.com/tpl-MNI152NLin2009cSym/tpl-MNI152NLin2009cSym_"
MNI_FILES: dict[str, tuple[str, str]] = {
    "mni2009c_sym_t1w.nii.gz": (
        "res-1_T1w.nii.gz",
        "03caee44e8007fc4d2a1c9056f111cfc2b123619e3940b259724774b7671f87f",
    ),
    "mni2009c_sym_brain.nii.gz": (
        "res-1_desc-brain_mask.nii.gz",
        "6fdb662663d5c0a32ae88c51ef126a99de82200f29030a84333c5fcf944d7459",
    ),
}


def sources() -> dict[str, tuple[str, str]]:
    """Every file: its name in RAW_DIR -> (URL, SHA-256)."""
    sri24 = {name: (BASE_URL + name, digest) for name, digest in FILES.items()}
    mni = {
        name: (MNI_URL + there, digest) for name, (there, digest) in MNI_FILES.items()
    }
    return sri24 | mni


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_url(url: str) -> str:
    """Return url if it is https on one of the two hosts; refuse anything else (D137)."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        raise ValueError(f"refused: not https: {url}")
    if (
        parts.hostname not in ALLOWED_HOSTS
        or parts.port is not None
        or parts.username
        or parts.password
    ):
        raise ValueError(f"refused: host not allowed: {url}")
    return url


def fetch(url: str) -> bytes:
    checked = check_url(url)
    # Reason for the nosemgrep below: the URL was just checked by check_url(), which allows only
    # https on the two hosts in ALLOWED_HOSTS and refuses file:// and every other host.
    opened = urllib.request.urlopen(checked, timeout=TIMEOUT_S)  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected  # fmt: skip
    with opened as response:
        data: bytes = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(f"{url}: larger than {MAX_BYTES} bytes")
    return data


def main() -> int:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    failed = 0
    for name, (url, expected) in sources().items():
        target = RAW_DIR / name
        if target.exists() and sha256(target.read_bytes()) == expected:
            print(f"ok (already here)  {name}")
            continue
        data = fetch(url)
        if sha256(data) != expected:
            print(f"WRONG CHECKSUM     {name}: not saved")
            failed += 1
            continue
        target.write_bytes(data)
        print(f"ok                 {name}")
    if failed:
        print(f"{failed} file(s) failed the checksum. Nothing was built.")
        return 1
    print(f"All {len(sources())} files in {RAW_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
