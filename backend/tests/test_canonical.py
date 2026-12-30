"""Any 2D picture -> the form the 2D models were trained on (D258).

Drawn heads only, no patient's."""

import numpy as np
import numpy.typing as npt
import pytest
from PIL import Image
from scipy import ndimage

from app.inference.real2d.canonical import SIDE, View, canonicalise

Picture = npt.NDArray[np.uint8]


def head(side: int = 512, scale: float = 1.0) -> Picture:
    """An axial head as in the training pictures: skull, brain, folds the same on both sides."""
    y, x = np.mgrid[:side, :side].astype(np.float32)
    y, x = ((v - (side - 1) / 2) / (side * scale) for v in (y, x))
    a, b = 0.42, 0.33

    def oval(k: float) -> npt.NDArray[np.bool_]:
        return np.asarray((y / (a * k)) ** 2 + (x / (b * k)) ** 2 <= 1)

    out = np.zeros((side, side), np.float32)
    out[oval(1.0)] = 190  # scalp
    out[oval(0.94)] = 25  # skull
    out[oval(0.86)] = 105  # brain
    folds = np.sin(38 * y + 9 * np.abs(x)) + np.sin(55 * np.abs(x) + 14 * y)
    out += np.where(oval(0.84), 16 * folds, 0)
    for down in (-0.10, 0.08):  # the ventricles
        out[((y - down) / 0.07) ** 2 + ((np.abs(x) - 0.05) / 0.025) ** 2 <= 1] = 20
    out[oval(0.86) & (np.abs(x) < 0.004)] = 165  # the midline
    return np.asarray(np.clip(ndimage.gaussian_filter(out, 1.0), 0, 255), np.uint8)


def turned(picture: Picture, degrees: float) -> Picture:
    """Leaning clockwise by `degrees`."""
    return np.asarray(Image.fromarray(picture).rotate(-degrees, Image.Resampling.BICUBIC))


def likeness(a: Picture, b: Picture) -> float:
    return float(np.corrcoef(a.ravel().astype(float), b.ravel().astype(float))[0, 1])


def test_a_picture_in_the_training_form_is_not_touched() -> None:
    picture = head()
    result = canonicalise(picture)
    assert (result.changed, result.view) == (False, View.AXIAL)
    assert result.picture is picture
    mask = np.zeros_like(picture)
    assert result.on_original(mask) is mask


@pytest.mark.parametrize("degrees", [-40, -20, 20, 30])
def test_a_tilted_head_is_turned_upright(degrees: int) -> None:
    result = canonicalise(turned(head(), degrees))
    assert result.report["turned_degrees"] == pytest.approx(degrees, abs=2)
    assert result.picture.shape == (SIDE, SIDE)
    assert likeness(result.picture, canonicalise(head(scale=0.6)).picture) > 0.9


@pytest.mark.parametrize("degrees", [-8, 5])
def test_a_small_tilt_is_left_because_training_had_it(degrees: int) -> None:
    result = canonicalise(turned(head(), degrees))
    assert (result.changed, result.report["turned_degrees"]) == (False, 0)


def test_a_head_that_is_not_like_its_mirror_image_is_never_turned() -> None:
    """As in a side view: an outline like a head's, with nothing the same on both sides."""
    noise = ndimage.gaussian_filter(np.random.default_rng(3).normal(0, 1, (512, 512)), 9)
    filled = ndimage.binary_fill_holes(head() > 60)
    lopsided = np.where(filled, np.clip(120 + 2500 * noise, 30, 255), 0).astype(np.uint8)
    result = canonicalise(turned(lopsided, 25))
    assert result.report["turned_degrees"] == 0
    assert result.view is View.SIDE


@pytest.mark.parametrize("colour", [0, 128, 255])
def test_a_frame_with_text_is_cut_off(colour: int) -> None:
    page = np.full((720, 640), colour, np.uint8)
    page[60:572, 64:576] = head()
    for left in range(80, 300, 18):  # letters below the picture
        page[620:650, left : left + 9] = 255 - colour if colour != 128 else 0
    result = canonicalise(page)
    assert result.changed
    # Nothing of the page is left: the corners are black.
    corners = np.concatenate([result.picture[:60, :60], result.picture[-60:, -60:]])
    assert corners.max() <= 12
    assert likeness(result.picture, canonicalise(head(scale=0.6)).picture) > 0.9


def test_marks_beside_the_head_are_painted_out() -> None:
    picture = head().copy()
    picture[10:40, 10:18] = picture[10:40, 24:32] = 255
    result = canonicalise(picture)
    assert result.report["marks_removed"] is True
    assert result.picture[:45, :40].max() == 0


@pytest.mark.parametrize("change", ["small", "huge", "wide", "far away"])
def test_any_size_becomes_the_training_size(change: str) -> None:
    pictures = {
        "small": head(120),
        "huge": head(1400),
        "wide": np.pad(head(), ((0, 0), (40, 400))),
        "far away": head(scale=0.45),
    }
    result = canonicalise(pictures[change])
    assert result.picture.shape == (SIDE, SIDE)
    rows, columns = np.nonzero(result.picture > 40)
    assert (np.ptp(rows) + 1) / SIDE == pytest.approx(0.85, abs=0.03)
    assert (rows.min() + rows.max()) / 2 == pytest.approx(SIDE / 2, abs=6)
    assert (columns.min() + columns.max()) / 2 == pytest.approx(SIDE / 2, abs=6)


def test_brightness_is_scaled_as_the_training_pictures_were() -> None:
    dark = (head() * 0.3).astype(np.uint8)
    result = canonicalise(dark)
    low, high = np.percentile(dark, [0.5, 99.5])
    expected = (np.clip((dark - low) / (high - low), 0, 1) * 255).astype(np.uint8)
    assert np.abs(result.picture.astype(int) - expected).max() <= 1


@pytest.mark.parametrize("degrees", [0, 30])
def test_the_outline_goes_back_to_where_it_was(degrees: int) -> None:
    """A bright spot in a tilted, framed picture: found on the canonical one, placed back."""
    truth = np.zeros((512, 512), np.uint8)
    truth[210:260, 300:345] = 1
    picture = np.where(truth, 255, head() // 2).astype(np.uint8)
    picture, truth = turned(picture, degrees), (turned(truth * 255, degrees) > 127).astype(np.uint8)
    picture, truth = np.pad(picture, ((30, 90), (200, 20))), np.pad(truth, ((30, 90), (200, 20)))
    result = canonicalise(picture)
    assert result.changed
    spot = ndimage.binary_opening(result.picture > 215, iterations=6)
    back = result.on_original(spot.astype(np.uint8))
    assert back.shape == picture.shape
    assert 2 * (back & truth).sum() / (back.sum() + truth.sum()) > 0.93


def test_an_outline_smaller_than_a_pixel_is_not_lost() -> None:
    result = canonicalise(head(120))
    mask = np.zeros((SIDE, SIDE), np.uint8)
    mask[256, 256] = 1
    assert result.on_original(mask).sum() == 1
    with pytest.raises(ValueError, match="does not lie"):
        result.on_original(np.zeros((3, 3), np.uint8))


@pytest.mark.parametrize("shape", [(1, 1), (20, 300), (64, 64), (300, 40)])
def test_a_picture_without_a_head_comes_back_unchanged(shape: tuple[int, int]) -> None:
    result = canonicalise(np.zeros(shape, np.uint8))
    assert (result.changed, result.view) == (False, View.UNKNOWN)
    assert result.picture.shape == shape


def test_noise_never_breaks_it() -> None:
    rng = np.random.default_rng(0)
    for shape in ((33, 900), (200, 200), (511, 40)):
        result = canonicalise(rng.integers(0, 256, shape, dtype=np.uint8))
        assert result.picture.dtype == np.uint8 and result.picture.ndim == 2


def test_only_8_bit_grey_pictures_are_taken() -> None:
    with pytest.raises(ValueError, match="2D uint8"):
        canonicalise(np.zeros((50, 50, 3), np.uint8))
