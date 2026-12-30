"""The test split of BRISC 2025, and a random sample of its training split (as a reference for what
training pictures look like; seed 0, 100 per plane). BRISC 2025 (CC BY 4.0, kaggle.com/datasets/briscdataset/brisc2025) is read out
of the public zip with range requests: about a sixth of the whole download. No account is needed and
nothing about this project is sent.

    uv run python ../ml/evaluation/robust2d/fetch_brisc.py --data ../ml/evaluation/robust2d/data
"""

import argparse
import io
import random
import struct
import urllib.request
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

URL = "https://www.kaggle.com/api/v1/datasets/download/briscdataset/brisc2025"
WANTED = ("classification_task/test/", "segmentation_task/test/masks/")
CHUNK = 1 << 20


def get(first: int, last: int) -> bytes:
    for attempt in range(6):
        try:
            request = urllib.request.Request(
                URL, headers={"Range": f"bytes={first}-{last}"}
            )
            # Only the fixed https address above, so no outside value reaches it.
            with urllib.request.urlopen(request, timeout=60) as reply:  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected  # fmt: skip
                if reply.status != 206:
                    raise OSError("the server ignored the range")
                data = reply.read()
            if len(data) == last - first + 1:
                return data
        except OSError:
            if attempt == 5:
                raise
    raise OSError("incomplete range")


class Remote(io.RawIOBase):
    """Just enough of a file for zipfile to read the list of members."""

    def __init__(self) -> None:
        request = urllib.request.Request(URL, headers={"Range": "bytes=0-0"})
        # Only the fixed https address above, so no outside value reaches it.
        with urllib.request.urlopen(request, timeout=60) as reply:  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected  # fmt: skip
            self.size = int(reply.headers["Content-Range"].split("/")[1])
        self.at, self.tail_from = 0, max(0, self.size - 3 * CHUNK)
        self.tail = get(self.tail_from, self.size - 1)

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = 0) -> int:
        self.at = (0, self.at, self.size)[whence] + offset
        return self.at

    def tell(self) -> int:
        return self.at

    def read(self, n: int = -1) -> bytes:
        n = self.size - self.at if n < 0 else min(n, self.size - self.at)
        start, self.at = self.at, self.at + n
        if start < self.tail_from:
            return get(start, start + n - 1)
        return self.tail[start - self.tail_from : start - self.tail_from + n]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    out = ap.parse_args().data.resolve() / "brisc"
    members = zipfile.ZipFile(Remote()).infolist()
    todo = [
        m for m in members if not m.is_dir() and any(w in m.filename for w in WANTED)
    ]
    train = [
        m
        for m in members
        if "classification_task/train/" in m.filename and not m.is_dir()
    ]
    for plane in ("_ax_", "_co_", "_sa_"):
        found = sorted(
            (m for m in train if plane in m.filename), key=lambda m: m.filename
        )
        todo += random.Random(0).sample(found, 100)  # a sample, not a secret
    print(
        f"{len(todo)} of {len(members)} files, {sum(m.compress_size for m in todo) / 1e6:.0f} MB"
    )
    # Neighbours in the zip are fetched together.
    blocks: list[list[zipfile.ZipInfo]] = []
    for m in sorted(todo, key=lambda m: m.header_offset):
        last = blocks[-1] if blocks else None
        if last and m.header_offset - last[0].header_offset < CHUNK:
            last.append(m)
        else:
            blocks.append([m])

    def fetch(block: list[zipfile.ZipInfo]) -> None:
        paths = [
            out / PurePosixPath(m.filename.split("brisc2025/", 1)[-1]) for m in block
        ]
        if all(
            p.exists() and p.stat().st_size == m.file_size
            for p, m in zip(paths, block, strict=True)
        ):
            return
        first = block[0].header_offset
        end = block[-1].header_offset + block[-1].compress_size + 512
        data = get(first, min(end, last_byte))
        for path, m in zip(paths, block, strict=True):
            at = m.header_offset - first
            name, extra = struct.unpack("<HH", data[at + 26 : at + 30])
            raw = data[at + 30 + name + extra :][: m.compress_size]
            content = raw if m.compress_type == 0 else zlib.decompress(raw, -15)
            if zlib.crc32(content) != m.CRC or ".." in path.parts:
                raise OSError(f"damaged: {m.filename}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    last_byte = max(m.header_offset + m.compress_size for m in members)
    with ThreadPoolExecutor(12) as pool:
        list(pool.map(fetch, blocks))
    print("done", sum(1 for p in out.rglob("*") if p.is_file()))


if __name__ == "__main__":
    main()
