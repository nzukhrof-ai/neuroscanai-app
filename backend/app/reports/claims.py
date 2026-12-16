"""Which statements a sentence makes that can be compared with the segmentation: side, region,
volume. Region names come from the one fixed list (Region, app/inference/contract.py)."""

import re

from app.inference.contract import REGION_WORDS, Hemisphere, Region


def _words(*words: str) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(re.escape(w) for w in words) + r")\b", re.IGNORECASE)


_LEFT = _words("left", "left-sided")
_RIGHT = _words("right", "right-sided")
_BOTH = _words("bilateral", "bilaterally", "both hemispheres", "both sides")
_MIDLINE = _words("midline")
_REGIONS = {region: _words(*words) for region, words in REGION_WORDS.items()}
_VOLUME = re.compile(r"(\d+(?:\.\d+)?)\s*(?:ml|cc|cm3|cm³)(?!\w)", re.IGNORECASE)
_TUMOR_TYPE = _words("glioma", "glioblastoma", "meningioma", "pituitary", "adenoma")
_NEGATION = _words("no", "not", "without", "cannot", "neither", "nor")


def sides_in(sentence: str) -> set[Hemisphere]:
    left, right = bool(_LEFT.search(sentence)), bool(_RIGHT.search(sentence))
    sides = set()
    if _BOTH.search(sentence) or (left and right):
        sides.add(Hemisphere.BILATERAL)
    elif left or right:
        sides.add(Hemisphere.LEFT if left else Hemisphere.RIGHT)
    if _MIDLINE.search(sentence):
        sides.add(Hemisphere.MIDLINE)
    return sides


def regions_in(sentence: str) -> set[Region]:
    return {region for region, pattern in _REGIONS.items() if pattern.search(sentence)}


def volumes_in(sentence: str) -> list[float]:
    return [float(value) for value in _VOLUME.findall(sentence)]


def names_tumor_type(sentence: str) -> bool:
    return bool(_TUMOR_TYPE.search(sentence))


def is_negated(sentence: str) -> bool:
    return bool(_NEGATION.search(sentence))


def names_location(sentence: str) -> bool:
    return bool(sides_in(sentence) or regions_in(sentence))
