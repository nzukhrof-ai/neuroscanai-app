"""The distorted copies of the test pictures: what happens to an image between a scanner and a web page.
Each takes the grey picture and its outline and gives both back, changed the same way."""

import io

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def _turn(degrees):
    def go(a, m):
        # Clockwise, on black, in a frame of the same size, as a crooked screenshot or scan.
        return (
            np.asarray(Image.fromarray(a).rotate(-degrees, Image.Resampling.BICUBIC)),
            np.asarray(Image.fromarray(m).rotate(-degrees, Image.Resampling.NEAREST)),
        )

    return go


def _crop(a, m):
    """12% cut off on every side: the head reaches past the picture."""
    r, c = (round(0.12 * n) for n in a.shape)
    return a[r:-r, c:-c], m[r:-r, c:-c]


def _zoom_out(a, m):
    """The picture at 55% on a wide black page, off the centre."""
    rows, columns = a.shape
    small = (max(1, round(columns * 0.55)), max(1, round(rows * 0.55)))
    out, mask = np.zeros((rows, round(columns * 1.5)), np.uint8), None
    mask = np.zeros_like(out)
    top, left = round(rows * 0.08), round(columns * 0.12)
    where = np.s_[top : top + small[1], left : left + small[0]]
    out[where] = np.asarray(Image.fromarray(a).resize(small, Image.Resampling.BILINEAR))
    mask[where] = np.asarray(Image.fromarray(m).resize(small, Image.Resampling.NEAREST))
    return out, mask


def _framed(colour, words):
    def go(a, m):
        """A plain border (wider below), a line of text in it, and labels in the picture's corners."""
        rows, columns = a.shape
        side, below = round(0.07 * columns), round(0.16 * rows)
        big = np.full((rows + side + below, columns + 2 * side), colour, np.uint8)
        mask = np.zeros_like(big)
        big[side : side + rows, side : side + columns] = a
        mask[side : side + rows, side : side + columns] = m
        if words:
            im = Image.fromarray(big)
            draw = ImageDraw.Draw(im)
            size = max(9, round(0.045 * rows))
            font = ImageFont.load_default(size)
            ink = 255 if colour < 128 else 0
            draw.text(
                (side, side + rows + size // 2), "Figure 2. Axial MRI", ink, font=font
            )
            draw.text((side + 4, side + 2), "T1 +C", 255, font=font)
            draw.text((side + columns - 3 * size, side + 2), "R 12", 255, font=font)
            big = np.asarray(im)
        return big, mask

    return go


def _levels(f):
    def go(a, m):
        return np.clip(np.rint(f(a.astype(np.float32))), 0, 255).astype(np.uint8), m

    return go


def _jpeg(a, m):
    out = io.BytesIO()
    Image.fromarray(a).save(out, "JPEG", quality=30)
    return np.asarray(Image.open(out)), m


DISTORTIONS = {
    "rotated -30": _turn(-30),
    "rotated -20": _turn(-20),
    "rotated -10": _turn(-10),
    "rotated +10": _turn(10),
    "rotated +20": _turn(20),
    "rotated +30": _turn(30),
    "cropped 12% on each side": _crop,
    "zoomed out to 55%, wide black page": _zoom_out,
    "white border": _framed(255, False),
    "white border and text": _framed(255, True),
    "black border and text": _framed(0, True),
    "darker (x 0.45)": _levels(lambda a: a * 0.45),
    "brighter (+ 60)": _levels(lambda a: a + 60),
    "low contrast (x 0.5, + 50)": _levels(lambda a: a * 0.5 + 50),
    "high contrast (x 1.6)": _levels(lambda a: a * 1.6),
    "JPEG quality 30": _jpeg,
}
