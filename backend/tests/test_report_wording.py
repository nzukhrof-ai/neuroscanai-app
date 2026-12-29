"""The words beside a checked sentence (D201, D202): from the real checker on made-up masks."""

import numpy as np
import pytest

from app.inference.contract import Hemisphere
from app.models import InputType
from app.reports.contract import SentenceCheck, SentenceStatus, SideEvidence
from app.reports.wording import ShownCheck, _side_reason, shown_check
from tests.test_cgvm_checker import blank, check, left_frontal, mask_file
from tests.test_cgvm_mask_facts import box
from tests.test_reports import card, check_one


def shown(sentence: str, mask: object = None, facts: object = None) -> ShownCheck:
    found = check(sentence, left_frontal() if mask is None else mask, facts)  # type: ignore[arg-type]
    return shown_check(sentence, found)


@pytest.mark.parametrize(
    ("sentence", "label"),
    [
        ("The tumor is in the left hemisphere.", "Location verified"),
        ("The tumor involves the frontal lobe.", "Location verified"),
        ("The volume is 1 ml.", "Matches the measured volume"),
        ("The mass measures 12 mm.", "Matches the measured size"),
        ("The tumor does not cross the midline.", "Matches the outline"),
        ("A 1 ml mass is in the left frontal lobe.",
         "Matches the measured volume. Location verified"),
    ],
)  # fmt: skip
def test_a_match_has_a_label_and_nothing_else(sentence: str, label: str) -> None:
    out = shown(sentence)
    assert set(out.label.split(". ")) == set(label.split(". "))
    assert (out.status, out.reason, out.claims) == ("verified", None, [])


@pytest.mark.parametrize(
    ("sentence", "label", "reason"),
    [
        ("The tumor is in the right hemisphere.", "Location contradicted",
         "The outline is in the left hemisphere (100%)."),
        ("The tumor involves the right frontal lobe.", "Location contradicted",
         "No part of the outline is in the right frontal lobe."),
        ("There is no involvement of the left frontal lobe.", "Location contradicted",
         "100% of the outline is in the left frontal lobe."),
        ("The volume is 40 ml.", "Does not match the measured volume (measured 1 mL)",
         "The outline measures 1 mL."),
        ("The mass measures 40 mm.", "Does not match the measured size (measured 15.6 mm)",
         "The largest diameter of the outline is 15.6 mm, 12.7 mm within one slice."),
        ("The tumor crosses the midline.", "Contradicted by the outline",
         "The outline does not cross the midline (100% left, 0% right)."),
    ],
)  # fmt: skip
def test_a_contradiction_says_what_was_measured(sentence: str, label: str, reason: str) -> None:
    out = shown(sentence)
    assert (out.status, out.label, out.reason) == ("contradicted", label, reason)


def test_the_shares_are_written_in_the_reason() -> None:
    mostly = box(blank(), (0, 29), (40, 49), (10, 19))
    mostly = box(mostly, (30, 30), (40, 49), (10, 18))
    out = shown("The tumor is in the right hemisphere.", mostly)
    assert out.reason == "The outline is mostly in the left hemisphere (97%)."
    both = box(blank(), (20, 39), (40, 49), (10, 19))
    out = shown("The tumor is in the right hemisphere.", both)
    assert out.reason == "The outline is in both hemispheres (50% left, 50% right)."


def test_midline_by_the_scans_own_middle_has_its_own_reason() -> None:
    sides = {
        "side": Hemisphere.MIDLINE, "left_fraction": 0.44, "right_fraction": 0.56, "left_ml": 1.1,
        "right_ml": 1.4, "distance_to_plane_mm": 0.2, "named_zone": None,
    }  # fmt: skip
    own = SideEvidence.model_validate({**sides, "midline_structure_fraction": 0.4})
    assert (
        _side_reason(own)
        == "The middle of the head runs through the outline (44% left, 56% right)."
    )
    atlas = SideEvidence.model_validate({**sides, "midline_structure_fraction": 0.6})
    assert _side_reason(atlas) == "The outline is mostly in midline structures (60%)."


def test_cannot_verify_gives_the_plain_reason() -> None:
    two_d = card(input_type=InputType.IMAGE_2D)
    out = shown("The tumor is in the left hemisphere.", facts=two_d)
    assert (out.status, out.label) == ("cannot_verify", "Cannot verify")
    assert out.reason == "A single 2D image has no known orientation."
    off = box(blank((50, 50, 40)), (10, 19), (30, 39), (10, 19))
    assert "atlas" in str(shown("The tumor is in the left hemisphere.", off).reason)
    unknown = mask_file(left_frontal(), orientation_known=False)
    assert "orientation" in str(shown("The tumor is in the left hemisphere.", unknown).reason)
    near = box(blank(), (10, 19), (30, 39), (10, 19))
    assert "cannot be decided" in str(shown("The parietal lobe is spared.", near).reason)


def test_a_doubtful_sentence_with_several_claims_lists_them() -> None:
    out = shown("The tumor involves the left frontal lobe and measures 40 mm.")
    assert out.label.startswith("Does not match the measured size")
    assert len(out.claims) == 2 and "Location verified." in out.claims[0]


def test_no_claim_is_a_dash() -> None:
    out = shown("Review by a qualified specialist is required.")
    assert (out.label, out.reason, out.claims) == ("\N{EN DASH}", None, [])


def test_an_older_check_keeps_its_own_text_as_the_reason() -> None:
    facts = card()
    sentence = "The tumor is in the right hemisphere."
    old = check_one(sentence, facts)
    out = shown_check(sentence, old)
    assert (out.label, out.reason) == ("Location contradicted", old.evidence)
    before_claims = SentenceCheck(status=SentenceStatus.VERIFIED, evidence="Matches.")
    assert shown_check(sentence, before_claims).label == "Location verified"


def test_a_small_share_is_never_written_as_nothing_or_all() -> None:
    lots = np.ones((29, 25, 30), dtype=np.int16)
    mask = blank()
    mask[1:30, 32:57, 5:35] = lots
    mask[30, 40, 10:20] = 1
    out = shown("There is no extension into the left hemisphere.", mask)
    assert out.reason == "The outline is mostly in the left hemisphere (over 99%)."
