"""The Cheng brain tumor dataset (figshare 1512427, public), in ranges because figshare limits each
connection. Checked against figshare's own MD5 sums. Run it again to go on after a break.

    uv run python ../ml/evaluation/robust2d/fetch_cheng.py --data ../ml/evaluation/robust2d/data
"""

import argparse
import hashlib
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FILES = {  # name: (figshare file id, bytes, md5)
    "a.zip": (3381290, 214401279, "74b949ad33f042e6e103523091cd1428"),
    "b.zip": (3381296, 217848429, "7e8a875500d2c8a346f270538e29890e"),
    "c.zip": (3381293, 215563856, "8227bf6080cb71f15a88be8d25c79ae7"),
    "d.zip": (3381302, 231679762, "b378a80d6174e5317d59eb28430c6652"),
}
PART = 1 << 20


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--connections", type=int, default=20)
    args = ap.parse_args()
    folder = args.data / "zips"
    folder.mkdir(parents=True, exist_ok=True)
    lock, count = threading.Lock(), [0]
    jobs = []
    for name, (file_id, size, _) in FILES.items():
        path, done = folder / name, folder / f"{name}.done"
        if (
            not done.exists()
        ):  # a plain download that was broken off: its beginning is complete
            have = path.stat().st_size // PART if path.exists() else 0
            done.write_text("".join(f"{i}\n" for i in range(have)))
        with path.open("ab") as f:
            f.truncate(size)
        finished = set(done.read_text().split())
        parts = range((size + PART - 1) // PART)
        jobs += [(name, file_id, size, i) for i in parts if str(i) not in finished]
    print(len(jobs), "MB to go", flush=True)

    def fetch(job: tuple[str, int, int, int]) -> None:
        name, file_id, size, i = job
        first, last = i * PART, min(size, (i + 1) * PART) - 1
        request = urllib.request.Request(
            f"https://ndownloader.figshare.com/files/{file_id}",
            headers={"Range": f"bytes={first}-{last}"},
        )
        data = b""
        for _ in range(40):
            try:
                # Only the fixed https address above, so no outside value reaches it.
                with urllib.request.urlopen(request, timeout=45) as reply:  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected  # fmt: skip
                    data = reply.read() if reply.status == 206 else b""
            except OSError:
                continue
            if len(data) == last - first + 1:
                break
        if len(data) != last - first + 1:
            raise OSError(f"{name}: part {i} did not arrive; run this again")
        with lock:
            with (folder / name).open("r+b") as f:
                f.seek(first)
                f.write(data)
            with (folder / f"{name}.done").open("a") as f:
                f.write(f"{i}\n")
            count[0] += 1
            if count[0] % 25 == 0:
                print(count[0], flush=True)

    with ThreadPoolExecutor(args.connections) as pool:
        list(pool.map(fetch, jobs))
    for name, (_, _, md5) in FILES.items():
        found = hashlib.md5(
            (folder / name).read_bytes(), usedforsecurity=False
        ).hexdigest()
        print(name, "ok" if found == md5 else "WRONG CHECKSUM")


if __name__ == "__main__":
    main()
