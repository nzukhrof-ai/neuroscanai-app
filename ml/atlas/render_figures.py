"""Draw axial, coronal and sagittal slices of the built 12-region map into docs/figures/.

Each region has one colour: the darker shade is the left side, the lighter shade the right side.
Hatched voxels (fine dots) got their region from the nearest-region fill. Radiological convention:
the patient's left is on the right of the picture, as in the app's viewer.

Run from the repository root (after build_regions.py):
    uv run --project backend python ml/atlas/render_figures.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import numpy.typing as npt
from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

from app.cgvm.atlas import FLAG_FILLED, Side, label_value, load_atlas
from app.inference.contract import Region

OUT = REPO / "docs" / "figures"
SCALE = 2
BACKGROUND = (11, 13, 16)  # the viewer's #0B0D10
TEXT = (229, 231, 235)
BASE: dict[Region, tuple[int, int, int]] = {
    Region.FRONTAL_LOBE: (31, 95, 191),
    Region.PARIETAL_LOBE: (22, 150, 110),
    Region.TEMPORAL_LOBE: (196, 120, 20),
    Region.OCCIPITAL_LOBE: (150, 70, 160),
    Region.INSULA: (200, 60, 60),
    Region.BASAL_GANGLIA: (170, 150, 20),
    Region.THALAMUS: (20, 150, 170),
    Region.CORPUS_CALLOSUM: (210, 210, 210),
    Region.VENTRICLES: (70, 110, 230),
    Region.BRAINSTEM: (160, 100, 60),
    Region.CEREBELLUM: (110, 160, 40),
    Region.SELLAR_REGION: (230, 80, 160),
}


def shade(rgb: tuple[int, int, int], side: Side) -> tuple[int, int, int]:
    if side is Side.LEFT:
        return tuple(int(c * 0.75) for c in rgb)  # type: ignore[return-value]
    return tuple(int(c + (255 - c) * 0.4) for c in rgb)  # type: ignore[return-value]


def colour_table() -> npt.NDArray[np.uint8]:
    lut = np.zeros((256, 3), dtype=np.uint8)
    lut[:] = BACKGROUND
    for region in Region:
        for side in Side:
            lut[label_value(region, side)] = shade(BASE[region], side)
    return lut


def to_picture(
    labels2d: npt.NDArray[np.uint8], filled2d: npt.NDArray[np.bool_]
) -> Image.Image:
    lut = colour_table()
    rgb = lut[labels2d].copy()
    dots = np.zeros_like(filled2d)
    dots[::3, ::3] = True
    rgb[filled2d & dots] = (rgb[filled2d & dots] * 0.45).astype(np.uint8)
    picture = Image.fromarray(rgb, mode="RGB")
    return picture.resize(
        (picture.width * SCALE, picture.height * SCALE), Image.Resampling.NEAREST
    )


def views(
    labels: npt.NDArray[np.uint8], filled: npt.NDArray[np.bool_], view: str, index: int
) -> Image.Image:
    """Arrays are RAS+ (x right, y anterior, z superior). Pictures: radiological, superior/anterior up."""
    # Axial and coronal: patient right on the left of the picture (radiological convention).
    if view == "axial":
        sl, fl = labels[:, :, index], filled[:, :, index]
        sl, fl = np.flipud(sl.T), np.flipud(fl.T)
        sl, fl = np.fliplr(sl), np.fliplr(fl)
    elif view == "coronal":
        sl, fl = labels[:, index, :], filled[:, index, :]
        sl, fl = np.flipud(sl.T), np.flipud(fl.T)
        sl, fl = np.fliplr(sl), np.fliplr(fl)
    else:  # sagittal: anterior on the left of the picture
        sl, fl = labels[index, :, :], filled[index, :, :]
        sl, fl = np.flipud(sl.T), np.flipud(fl.T)
        sl, fl = np.fliplr(sl), np.fliplr(fl)
    return to_picture(np.ascontiguousarray(sl), np.ascontiguousarray(fl))


def legend(
    width: int, font: ImageFont.ImageFont | ImageFont.FreeTypeFont
) -> Image.Image:
    rows = (len(Region) + 3) // 4
    picture = Image.new("RGB", (width, 26 + rows * 22), BACKGROUND)
    draw = ImageDraw.Draw(picture)
    draw.text(
        (8, 4),
        "Darker = left, lighter = right. Dotted = filled by nearest region. "
        "Radiological view: patient's left on the right.",
        fill=TEXT,
        font=font,
    )
    col_w = width // 4
    for n, region in enumerate(Region):
        cx, cy = 8 + (n % 4) * col_w, 26 + (n // 4) * 22
        draw.rectangle((cx, cy, cx + 12, cy + 12), fill=shade(BASE[region], Side.LEFT))
        draw.rectangle(
            (cx + 14, cy, cx + 26, cy + 12), fill=shade(BASE[region], Side.RIGHT)
        )
        draw.text((cx + 32, cy), region.value, fill=TEXT, font=font)
    return picture


def sheet(
    view: str,
    indices: list[int],
    labels: npt.NDArray[np.uint8],
    filled: npt.NDArray[np.bool_],
) -> Image.Image:
    font = ImageFont.load_default()
    tiles = [views(labels, filled, view, i) for i in indices]
    gap = 8
    width = sum(t.width for t in tiles) + gap * (len(tiles) + 1)
    height = max(t.height for t in tiles) + 2 * gap + 18
    body = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(body)
    x = gap
    axis = {"axial": "z", "coronal": "y", "sagittal": "x"}[view]
    for tile, index in zip(tiles, indices, strict=True):
        body.paste(tile, (x, gap + 18))
        draw.text((x, gap), f"{view} {axis}={index}", fill=TEXT, font=font)
        if view != "sagittal":
            draw.text((x + 4, gap + 22), "R", fill=TEXT, font=font)
            draw.text((x + tile.width - 12, gap + 22), "L", fill=TEXT, font=font)
        x += tile.width + gap
    key = legend(width, font)
    out = Image.new("RGB", (width, height + key.height), BACKGROUND)
    out.paste(body, (0, 0))
    out.paste(key, (0, height))
    return out


def main() -> int:
    atlas = load_atlas()
    labels = atlas.labels
    filled = (atlas.flags & FLAG_FILLED) > 0
    sellar = np.argwhere(labels == label_value(Region.SELLAR_REGION, Side.LEFT))
    sellar_y = int(np.median(sellar[:, 1]))
    mid = int(atlas.midline_x + 0.5)
    plans = {
        "axial": [45, 62, 80, 100],
        "coronal": [sellar_y, 105, 75],
        "sagittal": [mid, mid + 25, mid - 40],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    for view, indices in plans.items():
        path = OUT / f"sri24_regions12_{view}.png"
        sheet(view, indices, labels, filled).save(path, optimize=True)
        print(f"written: {path.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
