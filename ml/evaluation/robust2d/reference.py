"""What training pictures look like, in the terms canonical.py uses. Training pictures only, never a
test picture. Writes results/reference.json: the numbers behind the constants in canonical.py.

    uv run python ../ml/evaluation/robust2d/reference.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))

import numpy as np
import pandas as pd
from app.inference.real2d.canonical import canonicalise
from PIL import Image

HERE = Path(__file__).parent
DATA = HERE / "data"
COLUMNS = [
    "head_share",
    "off_centre",
    "tilt_likeness",
    "low",
    "high",
    "longest",
    "aspect",
]


def main() -> None:
    names = pd.read_csv(DATA / "reference.csv", keep_default_na=False)
    names = names[names.source == "brisc"]
    rows = []
    for r in names.itertuples():
        a = np.asarray(Image.open(DATA / r.image).convert("L"))
        c = canonicalise(a)
        low, high = np.percentile(a, [0.5, 99.5])
        rows.append(
            {**c.report, "plane": r.plane, "low": low, "high": high, "view": c.view.value,
             "longest": max(a.shape), "aspect": max(a.shape) / min(a.shape)}
        )  # fmt: skip
    d = pd.DataFrame(rows)
    out = {}
    for plane, part in [("all", d), *d.groupby("plane")]:
        table = part[COLUMNS].astype(float).quantile([0.02, 0.5, 0.98]).round(3)
        out[plane] = {
            "n": len(part),
            "percentiles_2_50_98": {k: table[k].tolist() for k in COLUMNS},
            "changed": round(float(part.changed.mean()), 3),
            "turned": round(float((part.turned_degrees.fillna(0) != 0).mean()), 3),
            "views": part.view.value_counts(normalize=True).round(3).to_dict(),
        }
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results/reference.json").write_text(
        json.dumps(out, indent=1) + "\n", newline="\n"
    )
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
