"""A 2D picture from any source through the unchanged 2D models (ROBUST_2D_PREPROCESS=on, D258).

1. canonical.py brings the picture into the form the models were trained on.
2. predict.py analyses that picture, exactly as it does an upload with the setting off: the same MRI
   check, skull check, models and thresholds. The skull check also looks at the upload as it came:
   what it refuses there is refused, whatever the conversion made of it.
3. The outline goes back onto the uploaded picture, which is what the user sees.
4. A picture that does not look like an axial slice, or on which no head was found, is always marked
   uncertain. It is never refused for that: only the MRI check and the skull check refuse.

The MRI sequence cannot be told from the picture with these models (docs/2d_input_format.md): a T2
or FLAIR slice is not recognised here either.
"""

import dataclasses

import numpy as np

from app.core.processing import Stopwatch
from app.inference.real2d.canonical import View, canonicalise
from app.inference.real2d.loading import LoadedModels
from app.inference.real2d.predict import LIKELY_BRAIN, Real2dResult, Refusal, analyze_picture
from app.inference.real2d.skull_check import check_skull
from app.inference.real2d.slices import U8Image


def analyze_any_picture(models: LoadedModels, picture: U8Image) -> tuple[Real2dResult, U8Image]:
    """The result on the uploaded picture's own grid, and the picture as the models saw it."""
    watch = Stopwatch()
    with watch.step("prepare_image"):
        seen = canonicalise(picture)
    result = analyze_picture(models, seen.picture)
    if seen.changed and result.refusal is None:
        skull = check_skull(picture)
        gate = result.details["gate"]
        if skull.skull_stripped and gate["probability"] >= min(LIKELY_BRAIN, gate["threshold"]):
            details = {**result.details, "skull_check": skull.as_json()}
            result = Real2dResult(None, details, refusal=Refusal.SKULL_STRIPPED)

    details = dict(result.details)
    details["canonical"] = seen.report
    processing = details["processing"]
    details["processing"] = {**processing, "steps": [*watch.steps, *processing["steps"]]}

    finding = result.finding
    if finding is not None and finding.is_brain_mri and seen.view is not View.AXIAL:
        finding = finding.model_copy(update={"always_uncertain": True})

    mask = result.mask
    if mask is not None and seen.changed:
        mask = seen.on_original(mask)
        # The page says how much of the uploaded image is outlined.
        area = 100 * float(np.count_nonzero(mask)) / mask.size
        details["outline"] = {**details["outline"], "area_percent": area}
    return dataclasses.replace(result, finding=finding, details=details, mask=mask), seen.picture
