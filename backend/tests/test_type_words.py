"""The word check for tumor types in an edited sentence (D214)."""

import pytest

from app.inference.contract import TumorLabel
from app.reports.type_words import named_types, type_warning

GLIOMA, MENINGIOMA = TumorLabel.GLIOMA, TumorLabel.MENINGIOMA
PITUITARY, NO_TUMOR = TumorLabel.PITUITARY, TumorLabel.NO_TUMOR


@pytest.mark.parametrize(
    ("sentence", "named"),
    [
        ("The appearance suggests a glioma.", [GLIOMA]),
        ("Features of a high-grade Glioblastoma.", [GLIOMA]),
        ("Most likely a meningioma.", [MENINGIOMA]),
        ("Consistent with a pituitary tumour.", [PITUITARY]),
        ("Consistent with a macroadenoma.", [PITUITARY]),
        ("The pituitary gland is of normal size.", []),
        ("No tumor is seen.", [NO_TUMOR]),
        ("There is no evidence of a brain tumor.", [NO_TUMOR]),
        ("No tumor is seen in the scan.", [NO_TUMOR]),
        ("There is no mass effect.", []),
        ("No tumor is seen in the right frontal lobe.", []),
        ("A tumor is outlined in the left frontal lobe.", []),
        ("Glioma or meningioma.", [GLIOMA, MENINGIOMA]),
    ],
)
def test_the_types_a_sentence_names(sentence: str, named: list[TumorLabel]) -> None:
    assert named_types(sentence) == named


def test_the_warning_names_both_types() -> None:
    warning = type_warning("This is a meningioma.", accepted=frozenset({GLIOMA}), result=GLIOMA)
    assert warning == "This sentence names meningioma, but the result is glioma."
    assert (
        type_warning("No tumor is seen.", accepted=frozenset({PITUITARY}), result=PITUITARY)
        == "This sentence names no tumor, but the result is pituitary tumor."
    )


def test_the_results_own_type_and_no_type_give_no_warning() -> None:
    accepted = frozenset({GLIOMA, MENINGIOMA})  # uncertain: best guess and runner-up
    for sentence in ("A glioma is likely.", "Meningioma is possible.", "The outline is smooth."):
        assert type_warning(sentence, accepted=accepted, result=GLIOMA) is None
    assert type_warning("A pituitary adenoma.", accepted=accepted, result=GLIOMA) is not None
