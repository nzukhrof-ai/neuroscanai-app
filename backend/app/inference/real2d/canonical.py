"""Any 2D picture -> the form the 2D models were trained on (D258, docs/2d_input_format.md).

Runs once per upload, before the MRI check, when ROBUST_2D_PREPROCESS=on. After it every model makes
its own input from the result exactly as before (preprocess.py, segment.py, crop.py: unchanged).

1. Frame: a plain border round the picture, or a box drawn round it, is cut off.
2. Head: the largest bright area. What stands apart from it (text, marks) is painted out.
3. Tilt: the angle at which the head is most like its own mirror image, corrected only when the
   likeness is high and the head's long axis agrees, up to 45 degrees.
4. Place: a black 512 x 512 square, the head in the middle, as large as in the training pictures.
5. Brightness: the training pictures' own scaling (slices.to_u8).

A step is taken only where the picture lies outside what the training pictures show (the ranges
below, measured on training pictures only). A picture that has the training form already comes back
unchanged, pixel for pixel. Steps 3 and 4 are one affine map, so the outline goes back exactly.

It never decides anything: a picture is not made acceptable here, and what cannot be judged (a
side view, no clear head) is not turned. numpy, scipy and Pillow only.
"""

from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np
import numpy.typing as npt
from PIL import Image
from scipy import ndimage

from app.inference.real2d.slices import U8Image, to_u8

SIDE = 512  # the size of the training pictures
WORK = 256  # the head is looked for on a copy of this size

# ---- measured on training pictures (ml/evaluation/robust2d/reference.py)
HEAD_SHARE = 0.85  # the head's longer side, as a share of the square: the middle training picture
HEAD_SHARE_RANGE = (0.60, 1.01)
MAX_OFF_CENTRE = 0.10  # of the square's side
# Longer side by shorter side. The models did learn from pictures as long as this, stretched:
# padding those to a square made the MRI check refuse half of them (training pictures, D258).
MAX_ASPECT = 1.75
SIDES = (200, 600)  # the longer side in pixels: the type classifier's crop depends on it (crop.py)
LOW_UP_TO = 10.0  # the 0.5 percentile
HIGH_FROM = 100.0  # the 99.5 percentile
MARKS_FROM = 0.0005  # share of the picture

MAX_TILT = 45.0
MIN_TILT = 12.0  # less is within what the models saw in training (turned by up to 10 to 15 degrees)
MIN_LIKENESS = 0.60  # correlation of the head's inner structure with its mirror image
MAX_DISAGREEMENT = 6.0  # degrees between the angle of the inner structure and of the whole head
MAX_AXIS_GAP = 15.0  # degrees between the mirror line and the head's long axis
LONG_HEAD = 1.12  # length by width; a rounder head has no long axis worth asking
TILT_SIZE = 96

# What the picture shows. Measured on training pictures with a known plane: 98% of the side views
# are below the first limit and 98% of the axial ones above it; a front view goes on into the neck,
# so it often runs out of the picture. Front views are found less surely.
SIDE_VIEW_BELOW = 0.58  # the likeness
EDGE_CONTACT_FROM = 0.20  # share of the head's width that lies on the upper or lower edge


class View(StrEnum):
    AXIAL = "axial"
    SIDE = "side"
    FRONT = "front"
    UNKNOWN = "unknown"  # no head found


FloatImage = npt.NDArray[np.float32]
BoolImage = npt.NDArray[np.bool_]


@dataclass(frozen=True)
class Canonical:
    picture: U8Image
    changed: bool
    # Row and column in the original of a place in `picture`: original = matrix @ place + offset.
    matrix: npt.NDArray[np.float64]
    offset: npt.NDArray[np.float64]
    original_shape: tuple[int, int]
    view: View
    report: dict[str, bool | float | str | None] = field(default_factory=dict)

    def on_original(self, mask: npt.NDArray[np.uint8]) -> npt.NDArray[np.uint8]:
        """An outline drawn on `picture`, on the uploaded picture's own pixels (nearest)."""
        if mask.shape != self.picture.shape:
            raise ValueError("the outline does not lie on the picture")
        if not self.changed:
            return mask
        back = np.linalg.inv(self.matrix)
        placed: npt.NDArray[np.uint8] = ndimage.affine_transform(
            mask, back, -back @ self.offset, self.original_shape, order=0, mode="constant", cval=0
        )
        if mask.any() and not placed.any():
            # Smaller than one pixel of the original: the pixel it lies in.
            row, column = self.matrix @ np.argwhere(mask).mean(axis=0) + self.offset
            rows, columns = self.original_shape
            placed[min(max(round(row), 0), rows - 1), min(max(round(column), 0), columns - 1)] = 1
        return placed


@dataclass(frozen=True)
class _Head:
    mask: BoolImage
    marks: BoolImage  # bright areas that stand apart from it: text, arrows, logos
    background: float
    box: tuple[int, int, int, int]  # top, left, bottom, right (one past the end)


def _box(mask: BoolImage) -> tuple[int, int, int, int]:
    rows, columns = np.flatnonzero(mask.any(axis=1)), np.flatnonzero(mask.any(axis=0))
    return int(rows[0]), int(columns[0]), int(rows[-1]) + 1, int(columns[-1]) + 1


def _largest(mask: BoolImage) -> BoolImage:
    labels, count = ndimage.label(mask)
    if count < 2:
        return mask
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    result: BoolImage = labels == int(np.argmax(sizes))
    return result


def _reduced(picture: npt.NDArray[np.uint8], longest: int) -> tuple[U8Image, float]:
    """The picture with its longer side at most `longest`, and by how much it shrank."""
    factor = max(1.0, max(picture.shape) / longest)
    if factor == 1.0:
        return picture, 1.0
    rows, columns = (max(1, round(n / factor)) for n in picture.shape)
    small = Image.fromarray(picture).resize((columns, rows), Image.Resampling.BILINEAR)
    return np.asarray(small, dtype=np.uint8), factor


def _panel(work: U8Image) -> tuple[int, int, int, int]:
    """The picture inside plain borders and drawn boxes. A head never counts as one: the inside must
    fill its own box, which an oval does not."""
    top, left, bottom, right = 0, 0, *work.shape
    for _ in range(4):
        part = work[top:bottom, left:right].astype(np.float32)
        if min(part.shape) < 32:
            break
        ring = np.concatenate([part[0], part[-1], part[:, 0], part[:, -1]])
        colour = float(np.median(ring))
        plain, _ = ndimage.label(np.abs(part - colour) <= 14)
        edge = np.unique(np.concatenate([plain[0], plain[-1], plain[:, 0], plain[:, -1]]))
        outside = np.isin(plain, edge[edge > 0])
        rest = ndimage.binary_fill_holes(~outside)
        if not rest.any() or rest.all():
            break
        rest = _largest(ndimage.binary_opening(rest, iterations=1))
        if not rest.any():
            break
        t, le, b, r = _box(rest)
        area = (b - t) * (r - le)
        if area < 0.15 * part.size or rest[t:b, le:r].mean() < 0.97 or area >= 0.995 * part.size:
            break
        # One pixel less on each side: the border's blurred edge.
        top, left, bottom, right = top + t + 1, left + le + 1, top + b - 1, left + r - 1
    return top, left, bottom, right


def _find_head(work: U8Image) -> _Head | None:
    smooth = ndimage.gaussian_filter(work.astype(np.float32), 1.0)
    background = float(np.percentile(smooth, 1))
    bright = float(np.percentile(smooth, 99))
    if bright - background < 12:
        return None
    above = smooth > background + max(10.0, 0.10 * (bright - background))
    solid = ndimage.binary_fill_holes(above)
    # Thin things (text, lines) go; what touches the head only by a thin bridge comes off.
    reach = max(2, round(0.015 * max(work.shape)))
    opened = ndimage.binary_opening(np.pad(solid, reach, mode="edge"), iterations=reach)
    opened = opened[reach:-reach, reach:-reach]
    if not opened.any():
        return None
    core = _largest(opened)
    if core.mean() < 0.05:
        return None
    near = ndimage.binary_dilation(core, iterations=reach + 1)
    head = ndimage.binary_fill_holes(core | (solid & near))
    # An ear cut off by the slice, or noise, is darker or much smaller than text.
    marks = (smooth > background + 0.5 * (bright - background)) & ~near
    return _Head(head, marks & ~head, background, _box(head))


@dataclass(frozen=True)
class _Tilt:
    degrees: float  # how far the head leans clockwise
    likeness: float  # of the head's inner structure with its own mirror image at that angle
    outline_degrees: float  # the same angle asked of the whole head, scalp included
    axis_gap: float | None  # to the head's long axis; None: a round head has none


def _best_angle(small: FloatImage) -> tuple[float, float]:
    """The angle at which a picture is most like its own mirror image, and how much."""
    spectrum = np.conj(np.fft.rfft2(small))
    mirror = Image.fromarray(np.ascontiguousarray(small[:, ::-1]))
    norm = max(float((small * small).sum()), 1e-6)
    fill = float(small[0, 0])

    def likeness(angle: float) -> float:
        # A head leaning by a, mirrored, leans by -a: turned back by 2a it lies on itself.
        turned = np.asarray(
            mirror.rotate(-2 * angle, Image.Resampling.BILINEAR, fillcolor=fill), np.float32
        )
        # Over all shifts at once, so the centre need not be exact.
        return float(np.fft.irfft2(np.fft.rfft2(turned) * spectrum, small.shape).max()) / norm

    coarse = np.arange(-MAX_TILT, MAX_TILT + 1, 3.0)
    best = float(coarse[int(np.argmax([likeness(a) for a in coarse]))])
    fine = [float(a) for a in np.arange(best - 2.5, best + 2.51, 0.5) if abs(a) <= MAX_TILT]
    scores = [likeness(a) for a in fine]
    at = int(np.argmax(scores))
    return fine[at], scores[at]


def _tilt(work: U8Image, head: _Head) -> _Tilt:
    top, left, bottom, right = head.box
    side = max(bottom - top, right - left)
    square = np.zeros((side, side), np.float32)
    part = np.where(head.mask, work - np.float32(head.background), 0)[top:bottom, left:right]
    r0, c0 = (side - part.shape[0]) // 2, (side - part.shape[1]) // 2
    square[r0 : r0 + part.shape[0], c0 : c0 + part.shape[1]] = part
    small = np.asarray(
        Image.fromarray(square).resize((TILT_SIZE, TILT_SIZE), Image.Resampling.BILINEAR)
    )
    small = np.pad(small, TILT_SIZE // 4)  # room to turn in
    small = np.minimum(small, np.float32(np.percentile(small, 97)))
    soft = ndimage.gaussian_filter(small, 1.5)
    # Without the slow changes of brightness: folds, the midline, the skull.
    inner, likeness = _best_angle(soft - ndimage.gaussian_filter(small, 6.0))
    outline, _ = _best_angle(soft - soft.mean())

    rows, columns = np.nonzero(head.mask)
    spread, axes = np.linalg.eigh(np.cov(np.stack([rows, columns])))
    gap = None
    if np.sqrt(spread[1] / max(spread[0], 1e-6)) >= LONG_HEAD:
        down, across = axes[:, 1] if axes[0, 1] >= 0 else -axes[:, 1]
        gap = abs(float(np.degrees(np.arctan2(-across, down))) - inner)  # clockwise from upright
        gap = min(gap, 180 - gap)
    return _Tilt(inner, likeness, outline, gap)


def _turn(tilt: _Tilt) -> float:
    """The angle to correct, or 0 when it is small or not sure: all three signs must agree."""
    sure = (
        tilt.likeness >= MIN_LIKENESS
        and abs(tilt.degrees - tilt.outline_degrees) <= MAX_DISAGREEMENT
        and (tilt.axis_gap is None or tilt.axis_gap <= MAX_AXIS_GAP)
    )
    return tilt.degrees if sure and MIN_TILT <= abs(tilt.degrees) < MAX_TILT else 0.0


def _view(head: _Head, tilt: _Tilt) -> View:
    if tilt.likeness < SIDE_VIEW_BELOW:
        return View.SIDE
    width = head.box[3] - head.box[1]
    upper, lower = float(head.mask[0].sum()) / width, float(head.mask[-1].sum()) / width
    one_edge = max(upper, lower) >= EDGE_CONTACT_FROM and min(upper, lower) < EDGE_CONTACT_FROM / 2
    return View.FRONT if one_edge else View.AXIAL


def _brightness_fits(picture: U8Image) -> bool:
    low, high = np.percentile(picture, [0.5, 99.5])
    return bool(low <= LOW_UP_TO and high >= HIGH_FROM)


def _unchanged(
    picture: U8Image, view: View, report: dict[str, bool | float | str | None]
) -> Canonical:
    return Canonical(
        picture,
        False,
        np.eye(2),
        np.zeros(2),
        (picture.shape[0], picture.shape[1]),
        view,
        {**report, "view": view.value, "changed": False},
    )


def canonicalise(picture: U8Image) -> Canonical:
    if picture.ndim != 2 or picture.dtype != np.uint8 or min(picture.shape) < 1:
        raise ValueError("expected a 2D uint8 picture")
    if min(picture.shape) < 32:
        return _unchanged(picture, View.UNKNOWN, {"head_found": False})
    work, shrink = _reduced(picture, WORK)
    top, left, bottom, right = _panel(work)
    framed = (top, left, bottom, right) != (0, 0, *work.shape)
    panel = work[top:bottom, left:right]
    head = _find_head(panel)
    if head is None:
        return _unchanged(picture, View.UNKNOWN, {"head_found": False})

    longest, aspect = max(panel.shape), max(panel.shape) / min(panel.shape)
    t, le, b, r = head.box
    share = max(b - t, r - le) / longest
    off_centre = max(
        abs((t + b) / 2 - panel.shape[0] / 2), abs((le + r) / 2 - panel.shape[1] / 2)
    ) / longest  # fmt: skip
    tilt = _tilt(panel, head)
    view = _view(head, tilt)
    turn = _turn(tilt)
    marks = float(head.marks.mean()) > MARKS_FROM
    placed_well = (
        not framed
        and not turn
        and aspect <= MAX_ASPECT
        and SIDES[0] <= max(picture.shape) <= SIDES[1]
        and HEAD_SHARE_RANGE[0] <= share <= HEAD_SHARE_RANGE[1]
        and off_centre <= MAX_OFF_CENTRE
    )
    report: dict[str, bool | float | str | None] = {
        "head_found": True,
        "frame_removed": framed,
        "marks_removed": marks,
        "head_share": round(share, 3),
        "off_centre": round(off_centre, 3),
        "tilt_degrees": tilt.degrees,
        "tilt_likeness": round(tilt.likeness, 3),
        "tilt_outline_degrees": tilt.outline_degrees,
        "tilt_axis_gap": None if tilt.axis_gap is None else round(tilt.axis_gap, 1),
        "turned_degrees": turn,
        "moved": not placed_well,
    }
    if placed_well and not marks and _brightness_fits(picture):
        return _unchanged(picture, view, {**report, "brightness_scaled": False})

    # Paint out what is not the head, on the full picture.
    clean = picture
    if marks or framed:
        wide = max(3, round(0.03 * longest))
        keep = np.zeros(work.shape, dtype=bool)
        keep[top:bottom, left:right] = ndimage.binary_dilation(head.mask, iterations=wide)
        rows, columns = picture.shape
        full = Image.fromarray(keep).resize((columns, rows), Image.Resampling.NEAREST)
        clean = np.where(np.asarray(full), picture, np.uint8(round(head.background)))

    matrix, offset = np.eye(2), np.zeros(2)
    if not placed_well:
        matrix, offset = _placement(head, turn, (top, left), shrink)
        clean = _sampled(clean, matrix, offset, head.background)
    # As the training pictures were made, on the finished square: the same share of background.
    fits = _brightness_fits(clean)
    result = clean if fits else to_u8(clean.astype(np.float32))
    report = {**report, "brightness_scaled": not fits}
    shape = (picture.shape[0], picture.shape[1])
    return Canonical(
        np.ascontiguousarray(result),
        True,
        matrix,
        offset,
        shape,
        view,
        {**report, "view": view.value, "changed": True},
    )


def _placement(
    head: _Head, turn: float, corner: tuple[int, int], shrink: float
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """The map from the square back to the original: the head upright, centred, at its size."""
    a = np.radians(turn)
    # A step down and a step right in the upright picture, as steps in the original.
    axes = np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]])
    places = np.argwhere(head.mask ^ ndimage.binary_erosion(head.mask)) @ axes
    low, high = places.min(axis=0), places.max(axis=0) + 1
    size = float((high - low).max())
    step = size / (HEAD_SHARE * SIDE) * shrink  # original pixels per pixel of the square
    middle = axes @ ((low + high - 1) / 2)
    centre = (middle + np.array(corner) + 0.5) * shrink - 0.5
    matrix = axes * step
    return matrix, centre - matrix @ np.full(2, (SIDE - 1) / 2)


def _sampled(
    picture: U8Image,
    matrix: npt.NDArray[np.float64],
    offset: npt.NDArray[np.float64],
    background: float,
) -> U8Image:
    source = picture.astype(np.float32)
    step = float(np.sqrt(abs(np.linalg.det(matrix))))
    if step > 1.2:  # shrinking: smooth first, or fine lines break up
        source = ndimage.gaussian_filter(source, 0.5 * np.sqrt(step * step - 1))
    out = ndimage.affine_transform(
        source, matrix, offset, (SIDE, SIDE), order=1, mode="constant", cval=background
    )
    result: U8Image = np.clip(np.rint(out), 0, 255).astype(np.uint8)
    return result
