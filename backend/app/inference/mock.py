"""The mock analyzer ("mock-1"), used until the real models are ready (CLAUDE.md, Phase 2).

Deterministic: the same image always gives the same result, because every choice comes from a
SHA-256 of the pixels. It is not a model and its answers mean nothing medically; it exists so the
rest of the app (storage, facts card, viewer, report) can be built and tested end to end.

- Safety gate: an image with no contrast at all (every pixel the same) is "not a brain MRI".
- Label: glioma, meningioma, pituitary or no tumor; confidence 0.55 to 0.98, so roughly a third
  of results fall below the default 0.70 threshold and show as uncertain.
- Mask: an ellipsoid in the left or right half of the volume (in the middle for pituitary). The
  hemisphere and the volume are measured from that mask, so the facts card always agrees with
  the segmentation, as the real models' output must (the report check in Phase 3 relies on it).
"""

import hashlib
import math

import numpy as np

from app.inference.analyzer import AnalysisInput, Analyzer, AnalyzerOutput, MaskArray
from app.inference.contract import Finding, Hemisphere, Region, TumorLabel
from app.models import InputType

LABELS = (TumorLabel.GLIOMA, TumorLabel.MENINGIOMA, TumorLabel.PITUITARY, TumorLabel.NO_TUMOR)
LOBES = (Region.FRONTAL_LOBE, Region.PARIETAL_LOBE, Region.TEMPORAL_LOBE, Region.OCCIPITAL_LOBE)
MIN_CONFIDENCE = 0.55
CONFIDENCE_STEPS = 44  # 0.55, 0.56, ..., 0.98

MAX_HASHED_VALUES = 1_000_000  # larger images are sampled on a regular grid before hashing
RADIUS_FRACTION = 0.12  # of each side of the image
MIDLINE_BAND = 0.05  # centroid within 5 % of the centre counts as midline
_SIDE_POSITION = {Hemisphere.LEFT: 0.3, Hemisphere.RIGHT: 0.7, Hemisphere.MIDLINE: 0.5}


def _seed(pixels: np.ndarray) -> int:
    step = max(1, math.ceil((pixels.size / MAX_HASHED_VALUES) ** (1 / 3)))
    sample = np.ascontiguousarray(pixels[::step, ::step, ::step], dtype=np.float32)
    digest = hashlib.sha256(repr(pixels.shape).encode("ascii") + sample.tobytes()).digest()
    return int.from_bytes(digest[:8], "big")


def _blob(shape: tuple[int, ...], side: Hemisphere) -> MaskArray:
    """An ellipsoid; the first axis runs from left to right (RAS+)."""
    fractions = (_SIDE_POSITION[side], 0.5, 0.5)
    centre = [f * (n - 1) for f, n in zip(fractions, shape, strict=True)]
    radius = [max(n * RADIUS_FRACTION, 0.5) for n in shape]
    low = [max(0, math.floor(c - r)) for c, r in zip(centre, radius, strict=True)]
    high = [min(n, math.ceil(c + r) + 1) for c, r, n in zip(centre, radius, shape, strict=True)]
    grid = np.ogrid[low[0] : high[0], low[1] : high[1], low[2] : high[2]]
    distance = sum(((g - c) / r) ** 2 for g, c, r in zip(grid, centre, radius, strict=True))
    mask = np.zeros(shape, dtype=np.uint8)
    mask[low[0] : high[0], low[1] : high[1], low[2] : high[2]] = distance <= 1.0
    mask[tuple(round(c) for c in centre)] = 1  # never empty, however small the image
    return mask


def hemisphere_of(mask: MaskArray) -> Hemisphere:
    """Which half the mask's centre of mass lies in, along the left-to-right axis."""
    per_slice = mask.sum(axis=(1, 2), dtype=np.int64)
    centroid = float((per_slice * np.arange(mask.shape[0])).sum() / per_slice.sum())
    centre = (mask.shape[0] - 1) / 2
    if abs(centroid - centre) <= MIDLINE_BAND * mask.shape[0]:
        return Hemisphere.MIDLINE
    return Hemisphere.LEFT if centroid < centre else Hemisphere.RIGHT


class MockAnalyzer(Analyzer):
    name = "mock-1"
    is_mock = True

    def analyze(self, image: AnalysisInput) -> AnalyzerOutput:
        pixels = image.pixels
        if pixels.size == 0 or float(pixels.max()) <= float(pixels.min()):
            return AnalyzerOutput(Finding(is_brain_mri=False), None)

        seed = _seed(pixels)
        label = LABELS[seed % len(LABELS)]
        confidence = round(MIN_CONFIDENCE + ((seed >> 8) % CONFIDENCE_STEPS) / 100, 2)
        if label is TumorLabel.NO_TUMOR:
            finding = Finding(is_brain_mri=True, label=label, confidence=confidence)
            return AnalyzerOutput(finding, None)

        regions: tuple[Region, ...]
        if label is TumorLabel.PITUITARY:
            side, regions = Hemisphere.MIDLINE, (Region.SELLAR_REGION,)
        else:
            side = Hemisphere.LEFT if (seed >> 16) % 2 == 0 else Hemisphere.RIGHT
            regions = (LOBES[(seed >> 24) % len(LOBES)],)
        mask = _blob(pixels.shape, side)

        if image.input_type is InputType.IMAGE_2D:
            # No side or lobe on a 2D image (D70); the facts card would drop them anyway.
            hemisphere, regions, volume_ml = Hemisphere.CANNOT_VERIFY, (), None
        else:
            if image.voxel_volume_mm3 is None:
                raise ValueError("a volume without voxel size")
            hemisphere = hemisphere_of(mask)
            voxels = int(np.count_nonzero(mask))
            volume_ml = round(voxels * image.voxel_volume_mm3 / 1000.0, 2)
        finding = Finding(
            is_brain_mri=True,
            label=label,
            confidence=confidence,
            hemisphere=hemisphere,
            regions=regions,
            volume_ml=volume_ml,
        )
        return AnalyzerOutput(finding, mask)
