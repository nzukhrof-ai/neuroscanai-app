"""Does a sentence name another tumor type than the stored result, or say that there is a tumor when
none was found (or none when one was)? A word check, no model (D214, D247).

Used when a clinician edits a sentence: the outline can prove a place or a size wrong, never a
type. It looks at words only: "This is not a meningioma." names meningioma too, and the clinician
can save it after reading the warning.
"""

import re
from typing import Literal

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
    r"|\btumou?r\s+(?:(?:is|was)\s+)?(?:absent|not\s+(?:present|seen|visible|identified|found|"
    r"detected))\b"
    r"|\btumou?r[- ]free\b",
    _FLAGS,
)
# What says that there is a tumor, when a scan shows none (D247). "Lesion" alone does not: small
# white matter lesions are no tumor.
_ANY_TUMOR = re.compile(
    r"\b(?:tumou?rs?|neoplasms?|malignanc(?:y|ies)|metastas[ei]s|lymphomas?"
    r"|mass(?:es)?(?!\s+effect)"
    r"|(?:enhancing|space[- ]occupying|expansile|neoplastic|suspicious)\s+lesions?)\b",
    _FLAGS,
)
# A part of a sentence with one of these does not say that there is one.
_NOT_SAID = re.compile(
    r"\b(?:no|not|without|never|none|neither|nor|cannot|absent|absence|free|negative|unlikely|"
    r"exclud\w*|rul(?:e|es|ed|ing)\s+out|if|whether)\b|n't\b",
    _FLAGS,
)
_PARTS = re.compile(r"[.;:,]\s+|\b(?:but|however|although|though)\b", _FLAGS)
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


def says_tumor(sentence: str) -> bool:
    """The sentence says that there is a tumor, of a named type or not."""
    return any(
        (_ANY_TUMOR.search(part) or any(w.search(part) for w in _TYPE_WORDS.values()))
        and not _NOT_SAID.search(part)
        for part in _PARTS.split(sentence)
    )


def type_warning(
    sentence: str, *, accepted: frozenset[TumorLabel], result: TumorLabel, result_text: str = ""
) -> str | None:
    """`accepted`: the stored type; for an uncertain result also the runner-up."""
    other = [label for label in named_types(sentence) if label not in accepted]
    if not other:
        if result is TumorLabel.NO_TUMOR and says_tumor(sentence):  # D247
            return "This sentence says a tumor is present, but the result is no tumor."
        return None
    named = " and ".join(NAMES[label] for label in other)
    return f"This sentence names {named}, but the result is {result_text or NAMES[result]}."


Kind = Literal["tumor_presence", "tumor_type"]


def edit_says(
    sentence: str, *, accepted: frozenset[TumorLabel], result: TumorLabel
) -> tuple[Kind, str] | None:
    """How a sentence the clinician wrote contradicts the analysis, for the question before
    approving (D247): the kind, and "Your edit ..." without what the analysis found."""
    if result is TumorLabel.NO_TUMOR:
        # An uncertain "no tumor" may have a tumor type as the runner-up: naming it is accepted.
        named = [label for label in named_types(sentence) if label is not TumorLabel.NO_TUMOR]
        if says_tumor(sentence) and not (named and set(named) <= accepted):
            return "tumor_presence", "Your edit says a tumor is present"
        return None
    other = [label for label in named_types(sentence) if label not in accepted]
    if TumorLabel.NO_TUMOR in other:
        return "tumor_presence", "Your edit says there is no tumor"
    if other:
        return "tumor_type", f"Your edit names {' and '.join(NAMES[label] for label in other)}"
    return None
