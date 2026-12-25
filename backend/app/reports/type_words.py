"""Does a sentence name another tumor type than the stored result? A word check, no model (D214).

Used when a clinician edits a sentence: the outline can prove a place or a size wrong, never a
type. It looks at words only: "This is not a meningioma." names meningioma too, and the clinician
can save it after reading the warning.
"""

import re

from app.inference.contract import TumorLabel

_FLAGS = re.IGNORECASE
_TYPE_WORDS: dict[TumorLabel, re.Pattern[str]] = {
    TumorLabel.GLIOMA: re.compile(
        r"\b(?:\w*gliomas?|glioblastomas?|\w*astrocytomas?|oligodendrogliomas?)\b", _FLAGS
    ),
    TumorLabel.MENINGIOMA: re.compile(r"\bmeningiomas?\b", _FLAGS),
    # "Pituitary" is also a place: the gland, its fossa and its stalk are not a tumor type.
    TumorLabel.PITUITARY: re.compile(
        r"\bpituitary\b(?!\s+(?:gland|region|fossa|stalk|infundibulum|function))"
        r"|\b(?:macro|micro)?adenomas?\b",
        _FLAGS,
    ),
}
_TUMOR = (
    r"(?:tumou?rs?|mass(?:es)?|lesions?|neoplasms?|gliomas?|glioblastomas?|meningiomas?|"
    r"(?:pituitary\s+)?adenomas?|pituitary\s+tumou?rs?)"
)
# "No tumor in the insula" and "no mass effect" say where or how, not that there is no tumor.
_ONLY_SOMEWHERE = (
    r"(?!\s+(?:effect|extension|involvement|growth|spread|invasion|cross\w*|extend\w*|reach\w*|"
    r"involv\w*|components?|parts?|tissue|cores?|volume)\b)"
    r"(?!\s+(?:(?:is|was|are)\s+)?(?:seen\s+|found\s+|present\s+|visible\s+|identified\s+)?"
    r"(?:in|within|on|at|beyond|outside|across|near)\s+"
    r"(?!(?:the|this|either)\s+(?:brain|scan|image|mri|study|examination)\b))"
)
_NO_TUMOR = re.compile(
    rf"\b(?:no|without)\s+(?:(?:evidence|sign|signs)\s+of\s+)?(?:an?\s+|any\s+)?"
    rf"(?:brain\s+|intracranial\s+|visible\s+|focal\s+)?{_TUMOR}\b{_ONLY_SOMEWHERE}"
    r"|\btumou?r\s+is\s+(?:absent|not\s+(?:present|seen|visible|identified|found))\b"
    r"|\btumou?r[- ]free\b",
    _FLAGS,
)
NAMES: dict[TumorLabel, str] = {
    TumorLabel.GLIOMA: "glioma",
    TumorLabel.MENINGIOMA: "meningioma",
    TumorLabel.PITUITARY: "pituitary tumor",
    TumorLabel.NO_TUMOR: "no tumor",
    TumorLabel.CANNOT_DETERMINE: "a suspected tumor whose type cannot be determined",
}


def named_types(sentence: str) -> list[TumorLabel]:
    found = [label for label, words in _TYPE_WORDS.items() if words.search(sentence)]
    if _NO_TUMOR.search(sentence):
        found.append(TumorLabel.NO_TUMOR)
    return found


def type_warning(
    sentence: str, *, accepted: frozenset[TumorLabel], result: TumorLabel, result_text: str = ""
) -> str | None:
    """`accepted`: the stored type; for an uncertain result also the runner-up."""
    other = [label for label in named_types(sentence) if label not in accepted]
    if not other:
        return None
    named = " and ".join(NAMES[label] for label in other)
    return f"This sentence names {named}, but the result is {result_text or NAMES[result]}."
