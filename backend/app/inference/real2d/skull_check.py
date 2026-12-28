"""Does a 2D picture look skull-stripped (D188)? The 2D models were trained on images that include
the skull; on a slice without it (BraTS style) they are unreliable, so no result is shown.

A normal head has, from outside in: bright scalp, a dark ring (the skull), then the brain. A
skull-stripped slice is brain right up to the edge, on black. Two signs, both needed (D238):

1. the background is black: at least 98% of the pixels outside the head are 2 or less;
2. no dark skull ring: less than 15% of a band just under the edge is darker than 0.4 of the inside.

How bright the edge is against the inside is measured too, for the audit log only: on T2 the fluid
at the edge of a stripped brain is as bright as a scalp, so it let most T2 slices through (D238).

On slices of cases the limits were not chosen on: 237 of 240 stripped ones refused, 0 of 90 with a
skull (D238). Known misses: tightly cropped images and images with a grey background.
numpy and scipy only. Distances are relative to the head's size (the square root of its area).
"""

from dataclasses import dataclass

import numpy as np
from PIL import Image
from scipy import ndimage

from app.inference.real2d.slices import U8Image

HEAD_ABOVE = 12  # grey values above this belong to the head
BLACK_UP_TO = 2  # leaves room for JPEG noise
INSIDE_FROM = 0.15  # deeper than this: the brain itself
EDGE_TO = 0.04  # the outermost strip: the scalp, if there is one (measured, not judged)
RING_FROM, RING_TO = 0.02, 0.12  # where the skull lies
RING_DARKNESS = 0.4  # of the inside's brightness

MIN_BLACK_BACKGROUND = 0.98
MAX_DARK_RING = 0.15
# Larger pictures are measured on a smaller copy: the shape stays, the time does not grow.
MAX_SIDE = 1024


@dataclass(frozen=True)
class SkullCheck:
    """`skull_stripped` is False when nothing could be measured (no head, or no background)."""

    skull_stripped: bool
    black_background: float | None = None
    edge_ratio: float | None = None
    dark_ring: float | None = None

    def as_json(self) -> dict[str, float | bool | None]:
        return {
            "skull_stripped": self.skull_stripped,
            "black_background": self.black_background,
            "edge_ratio": self.edge_ratio,
            "dark_ring": self.dark_ring,
        }


def check_skull(picture: U8Image) -> SkullCheck:
    longest = max(picture.shape)
    if longest > MAX_SIDE:
        rows, columns = (max(1, round(n * MAX_SIDE / longest)) for n in picture.shape)
        small = Image.fromarray(picture).resize((columns, rows), Image.Resampling.BILINEAR)
        picture = np.asarray(small, dtype=np.uint8)

    labels, count = ndimage.label(ndimage.binary_fill_holes(picture > HEAD_ABOVE))
    if count == 0:
        return SkullCheck(False)
    sizes = ndimage.sum(labels > 0, labels, range(1, count + 1))
    head = labels == 1 + int(np.argmax(sizes))
    background = ~head
    # Padded, so the picture's own border counts as an edge of the head.
    depth = ndimage.distance_transform_edt(np.pad(head, 1))[1:-1, 1:-1] / np.sqrt(head.sum())
    inside = depth > INSIDE_FROM
    edge = (depth > 0) & (depth <= EDGE_TO)
    ring = (depth > RING_FROM) & (depth < RING_TO)
    if not (background.any() and inside.any() and edge.any() and ring.any()):
        return SkullCheck(False)

    brain = max(float(np.median(picture[inside])), 1.0)
    black = float((picture[background] <= BLACK_UP_TO).mean())
    edge_ratio = float(np.percentile(picture[edge], 75)) / brain
    dark = float((picture[ring] < RING_DARKNESS * brain).mean())
    return SkullCheck(
        skull_stripped=black >= MIN_BLACK_BACKGROUND and dark < MAX_DARK_RING,
        black_background=black,
        edge_ratio=edge_ratio,
        dark_ring=dark,
    )
