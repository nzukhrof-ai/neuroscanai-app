"""What must never be forced through (D258): skull-stripped slices, T2 slices, side and front views, with
ROBUST_2D_PREPROCESS off and on. From a few public 3D test scans outside the repository, three slices in
each direction, as they are and turned by 25 degrees. The MRI check, the skull check and the view only.

    uv run python ../ml/evaluation/robust2d/probe.py D:/testdata/3d
"""

import json
import sys
from pathlib import Path

sys.path[:0] = [
    str(Path(__file__).resolve().parents[3] / "backend"),
    str(Path(__file__).parent),
]

import nibabel as nib
import numpy as np
import pandas as pd
import torch
from app.core.config import get_settings
from app.inference.real2d import loading, manifest
from app.inference.real2d.canonical import canonicalise
from app.inference.real2d.predict import LIKELY_BRAIN
from app.inference.real2d.preprocess import gate_input
from app.inference.real2d.skull_check import check_skull
from app.inference.real2d.slices import to_u8
from evaluate import DATA, GATE_FROM
from PIL import Image

PLANES = {"sagittal": 0, "coronal": 1, "axial": 2}


def outcome(gate, picture, upload) -> str:
    with torch.inference_mode():
        p = float(torch.sigmoid(gate(gate_input(picture)))[0, 0])
    stripped = check_skull(picture).skull_stripped or check_skull(upload).skull_stripped
    if stripped and p >= LIKELY_BRAIN:
        return "refused, skull-stripped"
    return "accepted" if p >= GATE_FROM else "refused, no brain MRI"


def main() -> None:
    torch.set_num_threads(2)
    spec = manifest.GATE
    folder = get_settings().gate2_model_dir / spec.weights[0].relative
    data = loading._read_file(
        folder, spec, spec.weights[0], loading.MAX_MODEL_FILE_BYTES
    )
    gate = loading._network(spec, data, loading._timm_model)
    rows = []
    for scan in sorted(p for p in Path(sys.argv[1]).iterdir() if p.is_dir()):
        for sequence, code in (("T1C", "0000"), ("T2", "0001")):
            file = scan / f"{scan.name}_{code}.nii.gz"
            if not file.exists():
                continue
            image = nib.as_closest_canonical(nib.load(file))
            voxels, sizes = (
                np.asarray(image.dataobj, np.float32),
                image.header.get_zooms()[:3],
            )
            inside = np.argwhere(voxels > np.percentile(voxels, 60))
            if not len(inside):  # an empty T2, as every public pituitary scan has
                continue
            low, high = np.percentile(inside, [2, 98], axis=0)
            for plane, axis in PLANES.items():
                for part in (0.4, 0.5, 0.6):
                    at = int(low[axis] + part * (high[axis] - low[axis]))
                    flat = np.rot90(np.take(voxels, at, axis=axis))
                    across, down = (s for i, s in enumerate(sizes) if i != axis)
                    size = (round(flat.shape[1] * across), round(flat.shape[0] * down))
                    shown = Image.fromarray(to_u8(flat)).resize(
                        size, Image.Resampling.BILINEAR
                    )
                    for turned in (0, 25):
                        a = np.asarray(shown.rotate(-turned, Image.Resampling.BICUBIC))
                        c = canonicalise(a)
                        rows.append(
                            {
                                "group": "skull-stripped" if scan.name[:3] in ("GLI", "MEN") else "with skull",
                                "sequence": sequence, "plane": plane, "turned": turned, "scan": scan.name,
                                "off": outcome(gate, a, a), "on": outcome(gate, c.picture, a),
                                "view": c.view.value, "changed": c.changed,
                            }
                        )  # fmt: skip
    d = pd.DataFrame(rows)
    d.to_csv(DATA / "probe.csv", index=False)
    out = {}
    for name, part in d.groupby(["group", "sequence", "plane"]):
        out[", ".join(name)] = {
            "n": len(part),
            "off": part.off.value_counts().to_dict(),
            "on": part.on.value_counts().to_dict(),
            "on, accepted without the uncertain mark": int(
                ((part.on == "accepted") & (part.view == "axial")).sum()
            ),
        }
    text = json.dumps(out, indent=1)
    (Path(__file__).parent / "results/probe.json").write_text(text + "\n", newline="\n")
    print(text)


if __name__ == "__main__":
    main()
