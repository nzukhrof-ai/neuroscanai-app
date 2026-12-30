"""The locked 2D test images, rebuilt from the public downloads exactly as the training notebook did it
(ml/training/prep2d_kaggle.py: the same code for the 8-bit pictures, the duplicates and the split, seed
42). Checked against the numbers recorded at evaluation time (docs/benchmarks, results.json of cls4):
another count means it is not the locked set, and nothing is written.

    uv run python ../ml/evaluation/robust2d/split.py --data ../ml/evaluation/robust2d/data

Writes data/cheng/{images,masks}/*.png, data/test.csv and data/reference.csv (Cheng's training part and
a sample of BRISC's training split: what training pictures look like).
"""

import argparse
import io
import zipfile
from pathlib import Path

import h5py
import numpy as np
import pandas as pd
from PIL import Image

LABELS = {1: "meningioma", 2: "glioma", 3: "pituitary"}
SEED = 42
RECORDED = {
    ("cheng", "glioma"): 285,
    ("cheng", "meningioma"): 156,
    ("cheng", "pituitary"): 204,
    ("brisc", "glioma"): 71,
    ("brisc", "meningioma"): 161,
    ("brisc", "pituitary"): 83,
    ("brisc", "no_tumor"): 139,
}


def to_u8(a):
    lo, hi = np.percentile(a, [0.5, 99.5])
    return (np.clip((a - lo) / max(hi - lo, 1e-6), 0, 1) * 255).astype(np.uint8)


def thumb(a):
    a = a.astype(np.float32)
    m = a > np.percentile(a, 5) + 1e-3
    ys, xs = np.nonzero(m)
    if len(ys):
        a = a[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    t = np.asarray(
        Image.fromarray(a).resize((64, 64), Image.BILINEAR), dtype=np.float32
    )
    return (t - t.mean()) / (t.std() + 1e-6)


def dh(t):
    s = np.asarray(Image.fromarray(t).resize((17, 16), Image.BILINEAR))
    return np.packbits((s[:, 1:] > s[:, :-1]).flatten()).view(np.uint64)


def duplicates(thumbs: np.ndarray) -> list[tuple[int, int]]:
    """Pairs (a < b) that are the same picture, also mirrored (256-bit dHash, then correlation)."""
    flat, mirrored = thumbs, thumbs[:, :, ::-1].copy()
    h, hf = np.stack([dh(t) for t in flat]), np.stack([dh(t) for t in mirrored])
    first = flat.reshape(len(flat), -1) / flat[0].size
    second, second_m = flat.reshape(len(flat), -1), mirrored.reshape(len(flat), -1)
    pairs = []
    for i0 in range(0, len(h), 256):
        block = h[i0 : i0 + 256, None, :]
        d = np.minimum(
            np.bitwise_count(block ^ h[None]).sum(-1),
            np.bitwise_count(block ^ hf[None]).sum(-1),
        )
        for a, b in zip(*np.nonzero(d <= 20), strict=True):
            a += i0
            if b > a and max(first[a] @ second[b], first[a] @ second_m[b]) >= 0.985:
                pairs.append((int(a), int(b)))
    return pairs


def test_fold(kinds: pd.Series, groups: pd.Series, folds: int = 5) -> set[str]:
    """The groups of the first fold of StratifiedGroupKFold(5, shuffle=True, random_state=42), as
    scikit-learn made it when the split was locked. Its later versions put the shuffled groups back in
    order first, which gives another split."""
    names, group_of = np.unique(groups, return_inverse=True)
    classes, class_of = np.unique(kinds, return_inverse=True)
    counts = np.zeros((len(names), len(classes)))
    np.add.at(counts, (group_of, class_of), 1)
    total = counts.sum(axis=0)
    np.random.RandomState(SEED).shuffle(counts)
    fold_counts, first = np.zeros((folds, len(classes))), set()
    for g in np.argsort(-np.std(counts, axis=1), kind="mergesort"):
        best, least, fewest = 0, np.inf, np.inf
        for i in range(folds):
            fold_counts[i] += counts[g]
            spread = np.mean(np.std(fold_counts / total, axis=0))
            fold_counts[i] -= counts[g]
            size = fold_counts[i].sum()
            if spread < least or (np.isclose(spread, least) and size < fewest):
                best, least, fewest = i, spread, size
        fold_counts[best] += counts[g]
        if best == 0:
            first.add(names[g])
    return first


def cheng(data: Path) -> pd.DataFrame:
    done = data / "cheng/cases.csv"  # written last: everything is there
    if done.exists():
        return pd.read_csv(done, dtype={"src": str})
    for d in ("images", "masks"):
        (data / "cheng" / d).mkdir(parents=True, exist_ok=True)
    rows = []
    for archive in sorted((data / "zips").glob("[abcd].zip")):
        with zipfile.ZipFile(archive) as z:
            for name in z.namelist():
                stem = Path(name).stem
                if not name.endswith(".mat") or not stem.isdigit():
                    continue
                with h5py.File(io.BytesIO(z.read(name)), "r") as f:
                    cj = f["cjdata"]
                    label = int(np.array(cj["label"]).squeeze())
                    pid = "".join(chr(int(c)) for c in np.array(cj["PID"]).flatten())
                    img = np.array(cj["image"]).T.astype(np.float32)
                    msk = np.array(cj["tumorMask"]).T > 0
                case = f"CH_{int(stem):04d}"
                Image.fromarray(to_u8(img)).save(data / "cheng/images" / f"{case}.png")
                Image.fromarray(msk.astype(np.uint8)).save(
                    data / "cheng/masks" / f"{case}.png"
                )
                rows.append((int(stem), case, f"CHENG-{pid}", LABELS[label]))
    # The notebook's order: by the length of the number, then the number.
    rows.sort(key=lambda r: (len(str(r[0])), str(r[0])))
    df = pd.DataFrame(rows, columns=["src", "case", "patient_id", "tumor_type"])
    df.to_csv(done, index=False)
    return df


def locked(df: pd.DataFrame, pairs: list[tuple[str, str]]) -> pd.DataFrame:
    """Which Cheng slices are test, trainval or dropped (steps 2 and 3 of the notebook)."""
    kind, pid = (
        dict(zip(df.case, df.tumor_type, strict=True)),
        dict(zip(df.case, df.patient_id, strict=True)),
    )
    parent = {p: p for p in df.patient_id}

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    dropped = set()
    for a, b in pairs:
        if pid[a] != pid[b]:
            parent[root(pid[a])] = root(pid[b])
        if kind[a] != kind[b]:
            dropped |= {a, b}
    df["group"] = df.patient_id.map(root)
    keep = df[~df.case.isin(dropped)].reset_index(drop=True)
    groups = test_fold(keep.tumor_type, keep.group)
    df["split"] = np.where(
        df.case.isin(dropped),
        "dropped",
        np.where(df.group.isin(groups), "test", "trainval"),
    )
    return df


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    data = ap.parse_args().data.resolve()
    df = cheng(data)
    print(len(df), "Cheng slices,", df.patient_id.nunique(), "patients", flush=True)

    tests = sorted((data / "brisc/classification_task/test").rglob("*.jp*g"))
    names = [("cheng", c) for c in df.case] + [("brisc", p.stem) for p in tests]
    paths = [data / "cheng/images" / f"{c}.png" for c in df.case] + tests
    thumbs = np.stack([thumb(np.asarray(Image.open(p).convert("L"))) for p in paths])
    pairs = duplicates(thumbs)
    print(len(pairs), "duplicate pairs", flush=True)
    within = [
        (names[a][1], names[b][1])
        for a, b in pairs
        if names[a][0] == names[b][0] == "cheng"
    ]
    df = locked(df, within)
    overlap = {
        names[b][1]
        for a, b in pairs
        if names[a][0] == "cheng" and names[b][0] == "brisc"
    }
    repeated = {names[b][1] for a, b in pairs if names[a][0] == names[b][0] == "brisc"}

    def cheng_rows(part: pd.DataFrame) -> list[dict]:
        return [
            {"source": "cheng", "case": c, "label": t, "plane": "",
             "image": f"cheng/images/{c}.png", "mask": f"cheng/masks/{c}.png"}
            for c, t in zip(part.case, part.tumor_type)
        ]  # fmt: skip

    def brisc_rows(files: list[Path]) -> list[dict]:
        out = []
        for p in files:
            mask = data / "brisc/segmentation_task/test/masks" / f"{p.stem}.png"
            plane = next(w for w in ("ax", "co", "sa") if f"_{w}_" in p.name)
            out.append(
                {"source": "brisc", "case": p.stem, "label": p.parent.name.replace("notumor", "no_tumor"),
                 "plane": plane, "image": p.relative_to(data).as_posix(),
                 "mask": mask.relative_to(data).as_posix() if mask.exists() else ""}
            )  # fmt: skip
        return out

    test = pd.DataFrame(
        cheng_rows(df[df.split == "test"])
        + brisc_rows([p for p in tests if p.stem not in overlap | repeated])
    )
    found = test.groupby(["source", "label"]).size().to_dict()
    print(found)
    if found != RECORDED:
        raise SystemExit(f"NOT the locked test set; recorded: {RECORDED}")
    test.to_csv(data / "test.csv", index=False)
    train = sorted((data / "brisc/classification_task/train").rglob("*.jp*g"))
    reference = pd.DataFrame(cheng_rows(df[df.split == "trainval"]) + brisc_rows(train))
    reference.to_csv(data / "reference.csv", index=False)
    print("the locked test set:", len(test), "| reference pictures:", len(reference))


if __name__ == "__main__":
    main()
