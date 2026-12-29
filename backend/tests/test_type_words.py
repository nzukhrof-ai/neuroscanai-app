"""The word check for tumor types in an edited sentence (D214)."""

import pytest

from app.inference.contract import TumorLabel
from app.reports.type_words import edit_says, named_types, says_tumor, type_warning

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


@pytest.mark.parametrize(
    ("sentence", "says"),
    [
        ("Tumor detected.", True),
        ("There is a mass in the left frontal lobe.", True),
        ("An enhancing lesion is seen.", True),
        ("Findings are in keeping with a glioma.", True),
        ("No tumor was outlined, but a tumor is visible to me.", True),
        ("No tumor is seen.", False),
        ("Tumor not detected.", False),
        ("There is no evidence of a tumor.", False),
        ("A tumor cannot be excluded.", False),
        ("There is no mass effect.", False),
        ("The mass effect is mild.", False),
        ("Small white matter lesions are seen.", False),
        ("The pituitary gland is of normal size.", False),
        ("The ventricles are normal.", False),
    ],
)
def test_whether_a_sentence_says_that_there_is_a_tumor(sentence: str, says: bool) -> None:  # D247
    assert says_tumor(sentence) is says


def test_a_tumor_is_warned_about_when_none_was_found() -> None:  # D247
    none = frozenset({NO_TUMOR})
    warning = type_warning("Tumor detected.", accepted=none, result=NO_TUMOR)
    assert warning == "This sentence says a tumor is present, but the result is no tumor."
    assert type_warning("No tumor is seen.", accepted=none, result=NO_TUMOR) is None
    # A result with a tumor: the same words are no contradiction.
    assert type_warning("Tumor detected.", accepted=frozenset({GLIOMA}), result=GLIOMA) is None


@pytest.mark.parametrize(
    ("sentence", "result", "accepted", "said"),
    [
        ("A tumor is present.", NO_TUMOR, {NO_TUMOR}, ("tumor_presence", "a tumor is present")),
        ("A glioma is present.", NO_TUMOR, {NO_TUMOR}, ("tumor_presence", "a tumor is present")),
        ("A glioma is likely.", NO_TUMOR, {NO_TUMOR, GLIOMA}, None),  # uncertain, runner-up
        ("No tumor is seen.", GLIOMA, {GLIOMA}, ("tumor_presence", "there is no tumor")),
        ("This is a meningioma.", GLIOMA, {GLIOMA}, ("tumor_type", "meningioma")),
        ("This is a meningioma.", GLIOMA, {GLIOMA, MENINGIOMA}, None),  # uncertain, runner-up
        ("The outline is smooth.", GLIOMA, {GLIOMA}, None),
    ],
)
def test_what_an_edit_says_against_the_analysis(
    sentence: str, result: TumorLabel, accepted: set[TumorLabel], said: tuple[str, str] | None
) -> None:  # D247
    found = edit_says(sentence, accepted=frozenset(accepted), result=result)
    if said is None:
        assert found is None
    else:
        assert found is not None and found[0] == said[0] and found[1].endswith(said[1])
