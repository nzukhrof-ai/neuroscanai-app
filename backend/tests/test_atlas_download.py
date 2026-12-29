"""ml/atlas/download_sri24.py opens only https URLs on the pinned GitHub raw host (D137)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "ml" / "atlas" / "download_sri24.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("download_sri24", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DOWNLOAD = _load()


def test_pinned_urls_pass() -> None:
    for url, digest in DOWNLOAD.sources().values():
        assert len(digest) == 64
        assert DOWNLOAD.check_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "file://C:/Windows/win.ini",
        "http://raw.githubusercontent.com/neuroconductor/sri24/x/lpba40.nii.gz",
        "ftp://raw.githubusercontent.com/x",
        "https://example.com/lpba40.nii.gz",
        "https://raw.githubusercontent.com.evil.example/x",
        "https://evil.example/raw.githubusercontent.com/x",
        "https://raw.githubusercontent.com:8443/x",
        "https://user@raw.githubusercontent.com/x",
    ],
)
def test_other_urls_are_refused_before_opening(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*args: object, **kwargs: object) -> None:
        raise AssertionError("urlopen must not be called")

    monkeypatch.setattr(DOWNLOAD.urllib.request, "urlopen", never)
    with pytest.raises(ValueError, match="refused"):
        DOWNLOAD.fetch(url)
