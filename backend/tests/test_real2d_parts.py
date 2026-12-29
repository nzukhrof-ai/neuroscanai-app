"""The parts of the 2D pipeline added with the outline (D185 to D188), each alone and without the
real weights: the outline's input and pieces, the crop against the training script's own function,
the calibration formula, the cross-check, the skull check, and putting the outline back on the
stored image."""

import numpy as np
import numpy.typing as npt
import pytest
import torch
import torch.nn.functional as F  # noqa: N812
from PIL import Image
from scipy import ndimage

from app.inference.analyzer import AnalysisInput
from app.inference.real2d.crop import crop_input, type_probabilities
from app.inference.real2d.presence import Presence, cross_check
from app.inference.real2d.segment import outline, outline_from, segmenter_input, tumor_probability
from app.inference.real2d.skull_check import check_skull
from app.inference.real2d.slices import mask_on_image, model_slice
from app.models import InputType

MEAN = torch.tensor([0.485, 0.456, 0.406]).view(3, 1, 1)
STD = torch.tensor([0.229, 0.224, 0.225]).view(3, 1, 1)


def _picture(rows: int, columns: int, seed: int = 0) -> npt.NDArray[np.uint8]:
    return np.random.default_rng(seed).integers(0, 256, (rows, columns), dtype=np.uint8)


# ---------------------------------------------------------------- the outline


def test_the_segmenter_input_follows_the_training_scripts() -> None:
    picture = _picture(97, 131)
    # cls2d_crop.py, the segmentation block
    small = np.asarray(
        Image.fromarray(picture).resize((256, 256), Image.Resampling.BILINEAR), np.float32
    )
    expected = (torch.from_numpy(small / 255.0)[None].repeat(3, 1, 1) - MEAN) / STD
    actual = segmenter_input(picture)
    assert actual.shape == (1, 3, 256, 256) and actual.dtype == torch.float32
    assert torch.allclose(actual[0], expected, atol=1e-6)


class _BrightIsTumor(torch.nn.Module):
    """Outlines bright pixels, but only in the left half of what it sees, so a mirror image that is
    not turned back would show."""

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = torch.where(x[:, :1] > 0, 8.0, -8.0)
        out[..., 128:] = -8.0
        return out


def test_the_mirrored_answer_is_turned_back_and_averaged() -> None:
    picture = np.zeros((256, 256), np.uint8)
    picture[100:120, 20:40] = 255
    probability = tumor_probability(_BrightIsTumor(), segmenter_input(picture))
    assert probability.shape == (256, 256)
    # Seen only without the mirror: (sigmoid(8) + sigmoid(-8)) / 2 = 0.5 exactly, not above it.
    assert probability[110, 30] == pytest.approx(0.5, abs=1e-4)
    assert probability[110, 225] == pytest.approx(0.0, abs=1e-3)


def test_every_piece_is_kept_and_the_largest_is_named() -> None:
    probability = np.zeros((256, 256), np.float32)
    probability[10:20, 10:20] = 0.9  # 100 pixels
    probability[100:120, 100:120] = 0.51  # 400 pixels
    probability[200:210, 200:210] = 0.5  # not above the limit
    drawn = outline_from(probability, _picture(512, 256))
    assert drawn.pieces == 2
    assert drawn.area_percent == pytest.approx(100 * 500 / 65536)
    assert drawn.largest_percent == pytest.approx(100 * 400 / 65536)
    # On the picture's own grid: twice as many rows, the same columns.
    assert drawn.all_pieces.shape == drawn.largest_piece.shape == (512, 256)
    assert drawn.all_pieces[30, 15] and not drawn.largest_piece[30, 15]
    assert drawn.all_pieces[220, 110] and drawn.largest_piece[220, 110]
    assert drawn.all_pieces.sum() == 1000 and drawn.largest_piece.sum() == 800


def test_nothing_outlined_is_an_empty_outline() -> None:
    drawn = outline_from(np.zeros((256, 256), np.float32), _picture(50, 60))
    assert (drawn.pieces, drawn.area_percent, drawn.largest_percent) == (0, 0.0, 0.0)
    assert not drawn.all_pieces.any()


def test_a_segmenter_with_another_output_is_refused() -> None:
    class TwoMaps(torch.nn.Module):
        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return torch.zeros(1, 2, 256, 256)

    with pytest.raises(ValueError, match="one logit per pixel"):
        outline(TwoMaps(), _picture(20, 20))


# ---------------------------------------------------------------- the crop


def _training_crop(g: npt.NDArray[np.uint8], m: npt.NDArray[np.bool_]) -> torch.Tensor:
    """crop(g, m) of ml/training/cls2d_crop.py without its training-only lines."""
    H, W = g.shape  # noqa: N806
    rim = max(2, round(0.015 * max(H, W)))
    keep = ndimage.binary_dilation(m, iterations=rim)
    a = np.where(keep, g, 0).astype(np.float32) / 255.0
    ys, xs = np.where(ndimage.binary_dilation(m, iterations=rim))
    cy, cx = (ys.min() + ys.max()) / 2, (xs.min() + xs.max()) / 2
    side = max(ys.max() - ys.min(), xs.max() - xs.min()) * 1.25 + 16
    y0, x0 = int(round(cy - side / 2)), int(round(cx - side / 2))  # noqa: RUF046
    s = int(round(side))  # noqa: RUF046
    pad = np.zeros((s, s), np.float32)
    sy0, sx0, sy1, sx1 = max(y0, 0), max(x0, 0), min(y0 + s, H), min(x0 + s, W)
    pad[sy0 - y0 : sy1 - y0, sx0 - x0 : sx1 - x0] = a[sy0:sy1, sx0:sx1]
    x = F.interpolate(
        torch.from_numpy(pad)[None, None], size=(224, 224), mode="bilinear", align_corners=False
    )[0]
    x = x.repeat(3, 1, 1)
    result: torch.Tensor = (x - MEAN) / STD
    return result


@pytest.mark.parametrize(
    ("shape", "box"),
    [
        ((512, 512), (200, 260, 180, 300)),
        ((300, 410), (0, 40, 370, 410)),  # in a corner: the square reaches over the edge
        ((97, 131), (50, 51, 60, 61)),  # one pixel
        ((640, 480), (0, 640, 0, 480)),  # the whole picture
    ],
)
def test_the_crop_is_the_training_scripts_crop(
    shape: tuple[int, int], box: tuple[int, int, int, int]
) -> None:
    picture = _picture(*shape, seed=4)
    mask = np.zeros(shape, dtype=bool)
    mask[box[0] : box[1], box[2] : box[3]] = _picture(*shape, seed=5)[
        box[0] : box[1], box[2] : box[3]
    ] > (0 if box[1] - box[0] == 1 else 128)
    mask[box[0], box[2]] = True
    actual = crop_input(picture, mask)
    assert actual.shape == (1, 3, 224, 224) and actual.dtype == torch.float32
    assert torch.equal(actual[0], _training_crop(picture, mask))


def test_the_crop_shows_nothing_outside_the_outline_and_its_rim() -> None:
    mask = np.zeros((200, 200), dtype=bool)
    mask[90:110, 90:110] = True
    inside = np.zeros((200, 200), np.uint8)
    inside[80:120, 80:120] = 77
    outside = _picture(200, 200)
    outside[80:120, 80:120] = 77  # rim 3: everything the model may see is equal
    assert torch.equal(crop_input(inside, mask), crop_input(outside, mask))


def test_a_crop_needs_an_outline_on_the_picture() -> None:
    with pytest.raises(ValueError, match="at least one pixel"):
        crop_input(_picture(20, 20), np.zeros((20, 20), dtype=bool))
    with pytest.raises(ValueError, match="lie on the picture"):
        crop_input(_picture(20, 20), np.ones((20, 21), dtype=bool))


# ---------------------------------------------------------------- the calibration formula


class _LeftRight(torch.nn.Module):
    def __init__(self, left: list[float], right: list[float]) -> None:
        super().__init__()
        self.left, self.right = torch.tensor([left]), torch.tensor([right])

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.left if x[..., :4].mean() > x[..., 4:].mean() else self.right


def _softmax(z: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    e = np.exp(z - z.max())
    out: npt.NDArray[np.float64] = e / e.sum()
    return out


def test_each_models_flip_average_is_calibrated_before_the_models_are_averaged() -> None:
    """cls2d_calibrate.py: probs = mean over models of softmax(mean_flip_logits / T)."""
    x = torch.zeros(1, 3, 8, 8)
    x[..., :4] = 1.0
    first = np.array([[4.0, 0.0, 1.0], [0.0, 2.0, -1.0]])
    second = np.array([[0.0, 3.0, 0.0], [1.0, 1.0, 5.0]])
    models = tuple(_LeftRight(m[0].tolist(), m[1].tolist()) for m in (first, second))
    got = type_probabilities(models, x, 0.8287)
    per_model = [_softmax(m.mean(axis=0) / 0.8287) for m in (first, second)]
    assert np.allclose(got, np.mean(per_model, axis=0), atol=1e-6)
    assert sum(got) == pytest.approx(1.0, abs=1e-6)
    # Not cls4's order (logits averaged over the models first).
    other = _softmax((first.mean(axis=0) + second.mean(axis=0)) / 2 / 0.8287)
    assert not np.allclose(got, other, atol=1e-3)


def test_the_type_ensemble_refuses_wrong_shapes_and_settings() -> None:
    x = torch.zeros(1, 3, 8, 8)
    four = _LeftRight([0.0] * 4, [0.0] * 4)
    three = _LeftRight([0.0] * 3, [0.0] * 3)
    with pytest.raises(ValueError, match="one logit per type"):
        type_probabilities((four,), x, 1.0)
    for models, temperature in (((), 1.0), ((three,), 0.0)):
        with pytest.raises(ValueError, match="at least one model"):
            type_probabilities(models, x, temperature)


# ---------------------------------------------------------------- the cross-check


@pytest.mark.parametrize(
    ("tumor", "outlined", "expected"),
    [
        (0.9, 2.0, Presence.BOTH_TUMOR),
        (0.5, 0.1, Presence.BOTH_TUMOR),  # both limits count as reached
        (0.9, 0.0999, Presence.NOT_OUTLINED),
        (0.4999, 0.1, Presence.CHECKS_DISAGREE),
        (0.1, 0.0, Presence.BOTH_NO_TUMOR),
        (0.1, 0.0999, Presence.BOTH_NO_TUMOR),
    ],
)
def test_the_cross_check(tumor: float, outlined: float, expected: Presence) -> None:
    assert cross_check(tumor, outlined) is expected


# ---------------------------------------------------------------- the skull check


def _head(
    *, skull: bool, background: int = 0, size: int = 300, bright_rim: bool = False
) -> npt.NDArray[np.uint8]:
    """A round head: with a skull, a bright scalp and a dark ring lie around the brain. A bright
    rim without a skull is the fluid round a stripped brain on T2."""
    rows, columns = np.mgrid[:size, :size]
    r = np.hypot(rows - size / 2, columns - size / 2) / (size / 2)
    noise = np.random.default_rng(0).normal(0, 4, (size, size))
    image = np.full((size, size), float(background))
    image[r < 0.8] = 100 + noise[r < 0.8]
    if skull:
        image[(r >= 0.66) & (r < 0.75)] = 15
        image[(r >= 0.75) & (r < 0.8)] = 220
    if bright_rim:
        image[(r >= 0.72) & (r < 0.8)] = 220
    result: npt.NDArray[np.uint8] = np.clip(image, 0, 255).astype(np.uint8)
    return result


def test_a_head_without_its_skull_is_noticed() -> None:
    check = check_skull(_head(skull=False))
    assert check.skull_stripped is True
    assert check.black_background == 1.0
    assert check.dark_ring is not None and check.dark_ring < 0.15


def test_a_bright_rim_is_not_taken_for_a_scalp() -> None:
    """T2 of a stripped brain: the old rule let these through (D238)."""
    check = check_skull(_head(skull=False, bright_rim=True))
    assert check.edge_ratio is not None and check.edge_ratio > 1.4
    assert check.skull_stripped is True


def test_a_head_with_its_skull_is_not() -> None:
    check = check_skull(_head(skull=True))
    assert check.skull_stripped is False
    assert check.dark_ring is not None and check.dark_ring > 0.15


def test_a_picture_with_some_background_that_is_not_black_is_not_refused() -> None:
    """A normal picture that the old limit (95% black) refused had 95.03% (D238)."""
    picture = _head(skull=False)
    outside = np.flatnonzero(picture == 0)
    picture.ravel()[outside[: len(outside) * 4 // 100]] = 8  # 96% black, under HEAD_ABOVE
    check = check_skull(picture)
    assert check.black_background == pytest.approx(0.96, abs=0.005)
    assert check.skull_stripped is False


def test_both_signs_are_needed() -> None:
    # A known miss (D188): no skull, but the background is not black.
    grey = check_skull(_head(skull=False, background=6))
    assert grey.skull_stripped is False and grey.black_background == 0.0


@pytest.mark.parametrize("value", [0, 200])
def test_a_blank_picture_is_not_called_skull_stripped(value: int) -> None:
    assert check_skull(np.full((60, 60), value, np.uint8)).skull_stripped is False


def test_a_very_large_picture_is_measured_on_a_smaller_copy() -> None:
    assert check_skull(_head(skull=False, size=2000)).skull_stripped is True
    assert check_skull(_head(skull=True, size=2000)).skull_stripped is False


# ---------------------------------------------------------------- back on the stored image


@pytest.mark.parametrize("thin", [0, 1, 2])
def test_an_outline_on_a_dicom_slice_lands_on_the_voxels_it_was_drawn_on(thin: int) -> None:
    shape = [20, 30, 40]
    shape[thin] = 1
    voxels = np.zeros(shape, np.float32)
    voxels.ravel()[37] = 1000.0
    voxels.ravel()[38] = 900.0
    x, y, z = shape
    picture = model_slice(AnalysisInput(InputType.IMAGE_2D, voxels, 1.0), from_volume=True)
    mask = (picture > 0).astype(np.uint8)
    placed = mask_on_image(mask, (x, y, z), from_volume=True)
    assert np.array_equal(placed > 0, voxels > 0)


def test_an_outline_on_a_png_keeps_rows_and_columns() -> None:
    mask = (_picture(5, 7) > 128).astype(np.uint8)
    placed = mask_on_image(mask, (5, 7, 1), from_volume=False)
    assert np.array_equal(placed[:, :, 0], mask)


def test_an_outline_of_another_size_is_refused() -> None:
    mask = np.ones((5, 7), np.uint8)
    with pytest.raises(ValueError, match="does not fit"):
        mask_on_image(mask, (7, 5, 1), from_volume=False)
    with pytest.raises(ValueError, match="one voxel thick"):
        mask_on_image(mask, (5, 7, 2), from_volume=True)
