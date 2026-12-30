"""Before and after: the real 2D models with ROBUST_2D_PREPROCESS off and on (D258).

    uv run python ../ml/evaluation/robust2d/evaluate.py prepare clean
    uv run python ../ml/evaluation/robust2d/evaluate.py infer clean
    uv run python ../ml/evaluation/robust2d/evaluate.py report clean

- clean: every locked test picture (data/test.csv, split.py). distorted: the same small sample for each
  distortion (distort.py), `--per-group` pictures from each source and class, seed 0. dev: training
  pictures of BRISC (data/reference), to try things out on; they have no outline to compare with.
- The app's own functions make the models' inputs and put the answers together; the networks are loaded
  from the same checked files. They run one after another instead of side by side, because all twelve
  together need more memory than this laptop has free.
- Every model is measured on every picture, whatever the MRI check says about it. Dice is measured on the
  picture as uploaded, after the outline was mapped back.
- Answers are kept by the picture's checksum: a picture that the conversion did not change is the same
  picture and is not computed twice. Run a step again to go on after a break.
"""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "backend"), str(Path(__file__).parent)]

import numpy as np
import pandas as pd
from app.inference.real2d import manifest
from app.inference.real2d.canonical import canonicalise
from app.inference.real2d.skull_check import check_skull
from distort import DISTORTIONS
from PIL import Image

DATA = Path(__file__).parent / "data"
PICTURES, ANSWERS = DATA / "pictures", DATA / "answers"
TYPES = [c.value for c in manifest.CROP_CLASS_ORDER]
CLASSES = [c.value for c in manifest.CLASS_ORDER]
GATE_FROM = 0.9975519776344299  # gate_results.json
TEMPERATURE, CROP_TEMPERATURE = 0.6108237321609229, 0.8287
BATCH = 4  # pictures; each goes in with its mirror image


# ------------------------------------------------------------------------------ prepare


def load(row):
    a = np.asarray(Image.open(DATA / row.image).convert("L"))
    if not isinstance(row.mask, str) or not row.mask or not (DATA / row.mask).exists():
        return a, np.zeros_like(a)
    m = (
        Image.open(DATA / row.mask)
        .convert("L")
        .resize(a.shape[::-1], Image.Resampling.NEAREST)
    )
    return a, (np.asarray(m) >= (1 if row.source == "cheng" else 128)).astype(np.uint8)


def kept(picture) -> str:
    picture = np.ascontiguousarray(picture)
    key = hashlib.sha256(str(picture.shape).encode() + picture.tobytes()).hexdigest()[
        :32
    ]
    path = PICTURES / f"{key}.png"
    if not path.exists():
        Image.fromarray(picture).save(path, compress_level=1)
    return key


def jobs(which: str, per_group: int):
    if which == "dev":
        test = pd.read_csv(DATA / "reference.csv", keep_default_na=False)
        test = test[test.source == "brisc"].sample(120, random_state=5)
    else:
        test = pd.read_csv(DATA / "test.csv", keep_default_na=False)
    if which == "distorted":
        shuffled = test.sample(frac=1, random_state=0)
        test = shuffled.groupby(["source", "label"]).head(per_group)
        return [
            (n, f, row) for n, f in DISTORTIONS.items() for row in test.itertuples()
        ]
    return [("clean", lambda a, m: (a, m), row) for row in test.itertuples()]


def prepare(which: str, per_group: int) -> None:
    PICTURES.mkdir(parents=True, exist_ok=True)
    rows, started = [], time.time()
    for name, change, row in jobs(which, per_group):
        a, truth = change(*load(row))
        converted = canonicalise(np.ascontiguousarray(a))
        rows.append(
            {
                "variant": name, "source": row.source, "case": row.case, "label": row.label,
                "plane": row.plane, "off": kept(a), "on": kept(converted.picture),
                "truth": kept(truth) if truth.any() else "", "changed": converted.changed,
                "view": converted.view.value, "matrix": json.dumps(converted.matrix.tolist()),
                "offset": json.dumps(converted.offset.tolist()),
                "report": json.dumps(converted.report),
            }
        )  # fmt: skip
        if len(rows) % 200 == 0:
            print(len(rows), f"{time.time() - started:.0f} s", flush=True)
    d = pd.DataFrame(rows)
    d.to_csv(DATA / f"{which}.csv", index=False)
    pictures = set(d.off) | set(d.on)
    print(
        f"{which}: {len(d)} pictures, {d.changed.mean():.1%} changed, {len(pictures)} to compute"
    )


# ------------------------------------------------------------------------------ infer


class Store:
    def __init__(self, name: str) -> None:
        ANSWERS.mkdir(parents=True, exist_ok=True)
        self.path, self.known = ANSWERS / f"{name}.jsonl", {}
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                key, value = json.loads(line)
                self.known[key] = value

    def add(self, items) -> None:
        with self.path.open("a") as f:
            for key, value in items:
                self.known[key] = value
                f.write(json.dumps([key, value]) + "\n")


def pack(mask) -> list[int]:
    """An outline as run lengths, row by row."""
    flat = np.concatenate([[0], mask.ravel().astype(np.int8), [0]])
    return np.flatnonzero(np.diff(flat)).tolist()


def unpack(edges, shape) -> np.ndarray:
    flat = np.zeros(shape[0] * shape[1], np.uint8)
    for a, b in zip(edges[::2], edges[1::2], strict=True):
        flat[a:b] = 1
    return flat.reshape(shape)


def picture_of(key: str):
    return np.asarray(Image.open(PICTURES / f"{key}.png"))


def outline_of(key: str):
    """Exactly what the app draws, from the network's 256 x 256 answer."""
    from app.inference.real2d.segment import outline_from

    small = unpack(SEG.known[key], (256, 256)).astype(np.float32)
    return outline_from(small, picture_of(key))


def typed(key: str) -> bool:
    """The app asks for a type only with an outline of at least this share (presence.py)."""
    from app.inference.real2d.presence import MIN_OUTLINE_PERCENT

    if not SEG.known[key]:
        return False
    drawn = outline_of(key)
    return (
        bool(drawn.largest_piece.any()) and drawn.largest_percent >= MIN_OUTLINE_PERCENT
    )


def infer(which: str, only: str) -> None:
    import torch
    from app.core.config import get_settings
    from app.inference.real2d import loading
    from app.inference.real2d.crop import crop_input
    from app.inference.real2d.preprocess import classifier_input, gate_input
    from app.inference.real2d.segment import segmenter_input

    torch.set_num_threads(6)
    d = pd.read_csv(DATA / f"{which}.csv", keep_default_na=False)
    keys = list(dict.fromkeys([*d.off, *d.on]))
    s = get_settings()

    def network(folder, spec, item, build=loading._timm_model):
        data = loading._read_file(folder, spec, item, loading.MAX_MODEL_FILE_BYTES)
        net = loading._network(spec, data, build)
        return net.to(memory_format=torch.channels_last)

    def go(name, make_net, make_input, answer, wanted):
        store = SEG if name == "seg" else Store(name)
        todo = [k for k in wanted if k not in store.known]
        if not todo or (only and only != name):
            return
        net, started = make_net(), time.time()
        for i in range(0, len(todo), BATCH):
            part = todo[i : i + BATCH]
            x = torch.cat([make_input(k) for k in part]).to(
                memory_format=torch.channels_last
            )
            with torch.inference_mode():
                store.add(zip(part, answer(net, x), strict=True))
            if i % 200 == 0:
                print(
                    name,
                    f"{i}/{len(todo)}",
                    f"{time.time() - started:.0f} s",
                    flush=True,
                )
        print(name, "done", f"{time.time() - started:.0f} s", flush=True)

    def both(net, x):
        out = net(torch.cat([x, torch.flip(x, [3])]))
        return ((out[: len(x)] + out[len(x) :]) / 2).double().tolist()

    def drawn(net, x):
        out = torch.sigmoid(net(torch.cat([x, torch.flip(x, [3])])))
        mean = (out[: len(x)] + torch.flip(out[len(x) :], [3])) / 2
        return [pack(one[0].numpy() > manifest.SEGMENTER_THRESHOLD) for one in mean]

    g, c, u, t = (
        manifest.GATE,
        manifest.CLASSIFIER,
        manifest.SEGMENTER,
        manifest.CROP_CLASSIFIER,
    )
    go(
        "gate",
        lambda: network(s.gate2_model_dir / g.weights[0].relative, g, g.weights[0]),
        lambda k: gate_input(picture_of(k)),
        lambda net, x: torch.sigmoid(net(x))[:, 0].double().tolist(),
        keys,
    )
    go(
        "seg",
        lambda: network(s.seg2d_model_path, u, u.weights[0], loading._unet),
        lambda k: segmenter_input(picture_of(k)),
        drawn,
        keys,
    )
    for i, item in enumerate(c.weights):
        go(
            f"cls4_{i}",
            lambda item=item: network(s.cls4_model_dir / item.relative, c, item),
            lambda k: classifier_input(picture_of(k)),
            both,
            keys,
        )
    outlined = [k for k in keys if k in SEG.known and typed(k)]
    for i, item in enumerate(t.weights):
        go(
            f"crop_{i}",
            lambda item=item: network(s.cls2d_crop_model_dir / item.relative, t, item),
            lambda k: crop_input(picture_of(k), outline_of(k).largest_piece),
            both,
            outlined,
        )


SEG = Store("seg")


# ------------------------------------------------------------------------------ report


def softmax(z, temperature):
    z = np.asarray(z) / temperature
    e = np.exp(z - z.max(-1, keepdims=True))
    return e / e.sum(-1, keepdims=True)


def dice(p, y) -> float:
    return float(2 * (p & y).sum() / max(p.sum() + y.sum(), 1))


def answers(which: str, folds: int = 5) -> pd.DataFrame:
    """One row per picture and mode, with what each model said. Rows without every answer are left
    out for both modes."""
    d = pd.read_csv(DATA / f"{which}.csv", keep_default_na=False)
    gate = Store("gate").known
    whole = [Store(f"cls4_{i}").known for i in range(folds)]
    crop = [Store(f"crop_{i}").known for i in range(folds)]
    rows, missing = [], 0
    for r in d.itertuples():
        pair = []
        for mode in ("off", "on"):
            key = getattr(r, mode)
            known = key in gate and key in SEG.known and all(key in w for w in whole)
            named = known and typed(key)
            if not known or (named and not all(key in c for c in crop)):
                break
            probabilities = softmax(
                np.mean([w[key] for w in whole], axis=0), TEMPERATURE
            )
            types = None
            if named:
                types = softmax([c[key] for c in crop], CROP_TEMPERATURE).mean(axis=0)
            overlap = None
            if r.truth:
                truth = picture_of(r.truth)
                drawn = outline_of(key).all_pieces.astype(np.uint8)
                if mode == "on" and r.changed:
                    drawn = placed_back(r, drawn, truth.shape)
                overlap = dice(drawn, truth)
            pair.append(
                {
                    "variant": r.variant, "mode": mode, "source": r.source, "case": r.case,
                    "label": r.label, "plane": r.plane, "gate": gate[key],
                    "stripped": any(  # the upload as it came is looked at too (robust.py)
                        check_skull(picture_of(k)).skull_stripped for k in {r.off, key}
                    ),
                    "cls4": CLASSES[int(np.argmax(probabilities))], "no_tumor": probabilities[3],
                    "type": TYPES[int(np.argmax(types))] if types is not None else "no_outline",
                    "confidence": float(max(types)) if types is not None else None,
                    "largest": outline_of(key).largest_percent, "dice": overlap,
                    "changed": r.changed, "view": r.view,
                }
            )  # fmt: skip
        if len(pair) == 2:
            rows += pair
        else:
            missing += 1
    if missing:
        print(f"{which}: {missing} of {len(d)} pictures not computed yet")
    return pd.DataFrame(rows)


def placed_back(r, drawn, shape):
    from app.inference.real2d.canonical import Canonical, View

    back = Canonical(
        picture_of(r.on), True, np.array(json.loads(r.matrix)), np.array(json.loads(r.offset)),
        shape, View(r.view),
    )  # fmt: skip
    return back.on_original(drawn)


def figures(d: pd.DataFrame) -> dict:
    tumor = d[d.label != "no_tumor"]
    passed = d.gate >= GATE_FROM
    out = {
        "n": len(d),
        "mri_check": float(passed.mean()),
        "called_stripped": float(d.stripped.mean()),
        "cls4": float((d.cls4 == d.label).mean()),
        "tumor_or_not": float(((d.no_tumor <= 0.5) == (d.label != "no_tumor")).mean()),
    }
    if len(tumor):
        named = tumor.type == tumor.label
        out |= {
            "tumors": len(tumor),
            "type": float(named.mean()),
            "dice": float(tumor.dice.mean()),
            # What a user gets: accepted, and the right type.
            "accepted_and_right_type": float(
                (named & passed[tumor.index] & ~tumor.stripped).mean()
            ),
        }
    return out


def report(which: str) -> None:
    d = answers(which)
    d.to_csv(DATA / f"{which}_answers.csv", index=False)
    if which == "distorted":
        groups = {"all distortions": d, **dict(list(d.groupby("variant", sort=False)))}
    else:
        groups = {
            "all": d,
            "cheng": d[d.source == "cheng"],
            "brisc": d[d.source == "brisc"],
        }
        groups |= {f"brisc {p}": g for p, g in d[d.plane != ""].groupby("plane")}
    out: dict = {}
    for name, part in groups.items():
        entry: dict = {m: figures(part[part["mode"] == m]) for m in ("off", "on")}
        on = part[part["mode"] == "on"]
        entry["changed"] = float(on.changed.mean())
        entry["views"] = on.view.value_counts(normalize=True).round(4).to_dict()
        out[name] = entry
        print(
            f"{name}: n {entry['off']['n']}, changed {entry['changed']:.0%}, {entry['views']}"
        )
        for key in entry["off"]:
            if key not in ("n", "tumors"):
                a, b = entry["off"][key], entry["on"][key]
                print(f"   {key:24} off {a:.4f}  on {b:.4f}  {100 * (b - a):+.2f} pp")
    results = Path(__file__).parent / "results"
    results.mkdir(exist_ok=True)
    (results / f"{which}.json").write_text(
        json.dumps(out, indent=1) + "\n", newline="\n"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["prepare", "infer", "report"])
    ap.add_argument("which", choices=["clean", "distorted", "dev"])
    ap.add_argument("--per-group", type=int, default=5)
    ap.add_argument(
        "--only", default="", help="one network: gate, seg, cls4_0 ... crop_4"
    )
    args = ap.parse_args()
    if args.what == "prepare":
        prepare(args.which, args.per_group)
    elif args.what == "infer":
        infer(args.which, args.only)
    else:
        report(args.which)


if __name__ == "__main__":
    main()
