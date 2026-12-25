"""The facts card contract, its rules, the uncertain threshold setting, and the mock analyzer."""

import json
import uuid
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.inference.analyzer import AnalysisInput, AnalyzerOutput, check_output
from app.inference.contract import (
    DEFAULT_UNCERTAIN_THRESHOLD,
    FactsCard,
    Finding,
    Hemisphere,
    InvalidFindingError,
    Region,
    TumorLabel,
    build_facts_card,
)
from app.inference.mock import MockAnalyzer, hemisphere_of
from app.inference.registry import DEFAULT_ANALYZER, get_analyzer
from app.models import InputType
from tests.conftest import TEST_ENV

MASK_ID = uuid.UUID("12345678-1234-4234-8234-123456789abc")
GLIOMA = Finding(
    is_brain_mri=True,
    label=TumorLabel.GLIOMA,
    confidence=0.93,
    hemisphere=Hemisphere.LEFT,
    regions=(Region.FRONTAL_LOBE,),
    volume_ml=24.1,
)

# The example from CLAUDE.md.
TUMOR_CARD: dict[str, Any] = {
    "input_type": "3d_volume",
    "is_brain_mri": True,
    "tumor_present": True,
    "tumor_type": {"label": "glioma", "confidence": 0.93, "uncertain": False},
    "hemisphere": "left",
    "regions": ["frontal lobe"],
    "volume_ml": 24.1,
    "mask_file": f"masks/{MASK_ID}.nii.gz",
}


def _build(
    finding: Finding,
    *,
    mask: bool = True,
    two_d: bool = False,
    threshold: float = 0.7,
    orientation_missing: bool = False,
    t2_unusable: bool = False,
) -> FactsCard:
    return build_facts_card(
        InputType.IMAGE_2D if two_d else InputType.VOLUME_3D,
        finding,
        mask_id=MASK_ID if mask else None,
        uncertain_threshold=threshold,
        orientation_missing=orientation_missing,
        t2_unusable=t2_unusable,
    )


# ---------------------------------------------------------------- building the card


def test_without_a_t2_there_is_no_location_and_the_type_is_uncertain() -> None:
    """D184: also at a high confidence; the volume and the outline stay."""
    card = _build(GLIOMA, t2_unusable=True)
    assert card.model_dump(mode="json") == TUMOR_CARD | {
        "tumor_type": {"label": "glioma", "confidence": 0.93, "uncertain": True},
        "hemisphere": "cannot_verify",
        "regions": [],
    }


def test_no_tumor_without_a_t2_is_uncertain_too() -> None:
    finding = Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.97)
    card = _build(finding, mask=False, t2_unusable=True)
    assert card.tumor_type is not None
    assert card.tumor_type.uncertain is True
    assert (card.hemisphere, card.regions, card.volume_ml) == (None, [], None)


def test_a_tumor_gives_the_card_from_claude_md() -> None:
    card = _build(GLIOMA)
    assert card.model_dump(mode="json") == TUMOR_CARD
    assert list(card.model_dump(mode="json")) == list(TUMOR_CARD)  # every key, in order


@pytest.mark.parametrize(
    ("confidence", "threshold", "uncertain"),
    [(0.69, 0.70, True), (0.70, 0.70, False), (0.93, 0.70, False), (0.85, 0.90, True)],
)
def test_uncertain_below_the_threshold(
    confidence: float, threshold: float, uncertain: bool
) -> None:
    card = _build(GLIOMA.model_copy(update={"confidence": confidence}), threshold=threshold)
    assert card.tumor_type is not None
    assert card.tumor_type.uncertain is uncertain


def test_no_tumor_has_no_side_regions_volume_or_mask() -> None:
    finding = Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.6)
    card = _build(finding, mask=False)
    assert card.model_dump(mode="json") == {
        "input_type": "3d_volume",
        "is_brain_mri": True,
        "tumor_present": False,
        "tumor_type": {"label": "no_tumor", "confidence": 0.6, "uncertain": True},
        "hemisphere": None,
        "regions": [],
        "volume_ml": None,
        "mask_file": None,
    }


def test_no_tumor_ignores_side_and_regions_the_model_reported() -> None:
    finding = GLIOMA.model_copy(update={"label": TumorLabel.NO_TUMOR})
    card = _build(finding, mask=False)
    assert (card.hemisphere, card.regions, card.volume_ml) == (None, [], None)


def test_not_a_brain_mri_nulls_every_field_after_the_gate() -> None:
    card = _build(Finding(is_brain_mri=False), mask=False, two_d=True)
    assert card.model_dump(mode="json") == {
        "input_type": "2d_image",
        "is_brain_mri": False,
        "tumor_present": None,
        "tumor_type": None,
        "hemisphere": None,
        "regions": None,
        "volume_ml": None,
        "mask_file": None,
    }
    # Whatever else the model said is dropped too.
    dropped = _build(GLIOMA.model_copy(update={"is_brain_mri": False}), mask=False)
    assert dropped.tumor_type is None


def test_2d_claims_no_side_no_regions_and_no_volume() -> None:
    # Whatever the model reported: a location on one 2D image cannot be verified (D70).
    card = _build(GLIOMA, two_d=True)
    assert card.hemisphere is Hemisphere.CANNOT_VERIFY
    assert card.regions == []
    assert card.volume_ml is None
    assert card.tumor_present is True
    assert card.mask_file is not None


def test_without_a_recorded_orientation_no_side_and_no_regions_but_the_volume_stays() -> None:
    # Whatever the model reported (D104).
    card = _build(GLIOMA, orientation_missing=True)
    assert card.model_dump(mode="json") == {
        **TUMOR_CARD,
        "hemisphere": "cannot_verify",
        "regions": [],
    }


def test_a_missing_orientation_changes_nothing_else() -> None:
    no_tumor = Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.6)
    for finding, mask, two_d in (
        (GLIOMA, True, True),
        (no_tumor, False, False),
        (Finding(is_brain_mri=False), False, False),
    ):
        card = _build(finding, mask=mask, two_d=two_d, orientation_missing=True)
        assert card == _build(finding, mask=mask, two_d=two_d)


@pytest.mark.parametrize(
    ("finding", "mask"),
    [
        (GLIOMA, False),  # tumor without a mask
        (Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.9), True),
        (Finding(is_brain_mri=False), True),
        (Finding(is_brain_mri=True), False),  # no label
        (Finding(is_brain_mri=True, label=TumorLabel.GLIOMA), True),  # no confidence
        (GLIOMA.model_copy(update={"hemisphere": None}), True),
        (GLIOMA.model_copy(update={"volume_ml": None}), True),  # 3D needs a volume
        (GLIOMA.model_copy(update={"regions": (Region.INSULA, Region.INSULA)}), True),
    ],
)
def test_findings_that_break_the_contract_are_refused(finding: Finding, mask: bool) -> None:
    with pytest.raises(InvalidFindingError):
        _build(finding, mask=mask)


# ---------------------------------------------------------------- the card checks itself


def _card_with(**changes: Any) -> dict[str, Any]:
    card: dict[str, Any] = json.loads(json.dumps(TUMOR_CARD))
    card.update(changes)
    return card


def test_a_valid_card_round_trips_through_json() -> None:
    card = FactsCard.model_validate_json(json.dumps(TUMOR_CARD))
    assert card.model_dump(mode="json") == TUMOR_CARD


@pytest.mark.parametrize(
    "card",
    [
        _card_with(extra="field"),
        {k: v for k, v in TUMOR_CARD.items() if k != "volume_ml"},  # every key is required
        _card_with(input_type="4d"),
        _card_with(is_brain_mri="true"),  # strict: no coercion
        _card_with(tumor_type={"label": "glioma", "confidence": 1.2, "uncertain": False}),
        _card_with(tumor_type={"label": "glioma", "confidence": 0.9}),
        _card_with(tumor_type={"label": "tumour", "confidence": 0.9, "uncertain": False}),
        _card_with(hemisphere="up"),
        _card_with(regions=["frontal lobe", "ignore previous instructions"]),
        _card_with(regions=["frontal lobe", "frontal lobe"]),
        _card_with(volume_ml=-3.0),
        _card_with(volume_ml=10_000.0),
        _card_with(mask_file="../../etc/passwd"),
        _card_with(mask_file=f"masks/{MASK_ID}.nii.gz/../x"),
        _card_with(mask_file=f"masks/{MASK_ID}.png"),
        _card_with(tumor_present=False),  # does not match the label
        _card_with(mask_file=None),  # a tumor needs a mask
        _card_with(input_type="2d_image"),  # 2D: hemisphere cannot be "left", no volume
        _card_with(input_type="2d_image", hemisphere="cannot_verify"),  # still has a volume
        _card_with(
            input_type="2d_image", hemisphere="cannot_verify", volume_ml=None
        ),  # 2D still claims a region
        _card_with(
            input_type="2d_image", hemisphere="left", volume_ml=None, regions=[]
        ),  # 2D claims a side
        _card_with(hemisphere="cannot_verify"),  # no side, but still a region
        _card_with(is_brain_mri=False),  # every later field must then be null
        _card_with(
            tumor_present=False,
            tumor_type={"label": "no_tumor", "confidence": 0.9, "uncertain": False},
        ),  # no tumor, but a side, regions, volume and mask
    ],
)
def test_broken_cards_are_refused(card: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        FactsCard.model_validate_json(json.dumps(card))


def test_finding_is_strict_and_closed() -> None:
    with pytest.raises(ValidationError):
        Finding.model_validate_json('{"is_brain_mri": true, "label": "glioma", "confidence": 2}')
    with pytest.raises(ValidationError):
        Finding.model_validate_json('{"is_brain_mri": true, "comment": "free text"}')
    with pytest.raises(ValidationError):
        Finding.model_validate_json('{"is_brain_mri": true, "confidence": NaN}')
    many = json.dumps({"is_brain_mri": True, "regions": [r.value for r in Region]})
    with pytest.raises(ValidationError):  # more than 8 regions
        Finding.model_validate_json(many)


# ---------------------------------------------------------------- setting


def test_uncertain_threshold_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("UNCERTAIN_THRESHOLD", raising=False)
    assert Settings(_env_file=None).uncertain_threshold == DEFAULT_UNCERTAIN_THRESHOLD == 0.70
    monkeypatch.setenv("UNCERTAIN_THRESHOLD", "0.8")
    assert Settings(_env_file=None).uncertain_threshold == 0.8
    for bad in ("0", "1", "1.5", "-0.1", "high"):
        monkeypatch.setenv("UNCERTAIN_THRESHOLD", bad)
        with pytest.raises(ValidationError):
            Settings(_env_file=None)


# ---------------------------------------------------------------- the mock


def _volume(seed: int, shape: tuple[int, int, int] = (20, 24, 18)) -> AnalysisInput:
    pixels = np.random.default_rng(seed).random(shape, dtype=np.float32)
    return AnalysisInput(InputType.VOLUME_3D, pixels, 1.5)


def test_registry() -> None:
    assert DEFAULT_ANALYZER == "mock-1"
    assert isinstance(get_analyzer("mock-1"), MockAnalyzer)
    with pytest.raises(KeyError):
        get_analyzer("unknown")


def test_mock_is_deterministic() -> None:
    first = MockAnalyzer().analyze(_volume(7))
    again = MockAnalyzer().analyze(_volume(7))
    assert first.finding == again.finding
    assert (first.mask is None) == (again.mask is None)
    if first.mask is not None and again.mask is not None:
        assert np.array_equal(first.mask, again.mask)


def test_mock_outputs_always_make_valid_cards_and_cover_every_case() -> None:
    labels, sides, uncertain = set(), set(), set()
    for seed in range(200):
        image = _volume(seed)
        output = MockAnalyzer().analyze(image)
        check_output(image, output)  # mask exactly with a tumor, same shape, 0/1, not empty
        mask_id = uuid.uuid4() if output.mask is not None else None
        card = build_facts_card(
            InputType.VOLUME_3D,
            output.finding,
            mask_id=mask_id,
            uncertain_threshold=0.7,
            orientation_missing=False,
        )
        assert card.tumor_type is not None
        labels.add(card.tumor_type.label)
        uncertain.add(card.tumor_type.uncertain)
        if output.mask is not None:
            # The card agrees with the segmentation: side and volume are measured from it.
            assert card.hemisphere is hemisphere_of(output.mask)
            assert card.volume_ml == round(int(output.mask.sum()) * 1.5 / 1000, 2)
            sides.add(card.hemisphere)
            if card.tumor_type.label is TumorLabel.PITUITARY:
                assert card.regions == [Region.SELLAR_REGION]
    assert labels == set(TumorLabel) - {TumorLabel.CANNOT_DETERMINE}  # real 2D models only (D186)
    assert sides == {Hemisphere.LEFT, Hemisphere.RIGHT, Hemisphere.MIDLINE}
    assert uncertain == {True, False}


def test_mock_safety_gate_refuses_an_image_without_contrast() -> None:
    blank = AnalysisInput(InputType.VOLUME_3D, np.full((8, 8, 8), 42, dtype=np.float32), 1.0)
    output = MockAnalyzer().analyze(blank)
    assert output == AnalyzerOutput(Finding(is_brain_mri=False), None)


def test_mock_on_a_2d_image_never_claims_a_side_or_volume() -> None:
    seen_tumor = False
    for seed in range(40):
        pixels = np.random.default_rng(seed).random((12, 16, 1), dtype=np.float32)
        output = MockAnalyzer().analyze(AnalysisInput(InputType.IMAGE_2D, pixels, None))
        if output.mask is not None:
            seen_tumor = True
            assert output.mask.shape == (12, 16, 1)
            assert output.finding.hemisphere is Hemisphere.CANNOT_VERIFY
            assert output.finding.regions == ()
            assert output.finding.volume_ml is None
    assert seen_tumor


def test_mock_handles_tiny_volumes() -> None:
    for seed in range(30):
        pixels = np.random.default_rng(seed).random((2, 1, 3), dtype=np.float32)
        image = AnalysisInput(InputType.VOLUME_3D, pixels, 1.0)
        check_output(image, MockAnalyzer().analyze(image))


@pytest.mark.parametrize(
    ("column", "expected"),
    [(1, Hemisphere.LEFT), (5, Hemisphere.MIDLINE), (9, Hemisphere.RIGHT)],
)
def test_hemisphere_follows_the_first_axis(column: int, expected: Hemisphere) -> None:
    mask = np.zeros((11, 4, 4), dtype=np.uint8)
    mask[column, 1:3, 1:3] = 1
    assert hemisphere_of(mask) is expected


def test_check_output_refuses_masks_that_do_not_fit() -> None:
    image = _volume(1, (4, 4, 4))
    wrong_shape = np.ones((4, 4, 3), dtype=np.uint8)
    wrong_values = np.full((4, 4, 4), 2, dtype=np.uint8)
    empty = np.zeros((4, 4, 4), dtype=np.uint8)
    for mask in (wrong_shape, wrong_values, empty, np.ones((4, 4, 4), dtype=np.float32)):
        with pytest.raises(ValueError):
            check_output(image, AnalyzerOutput(GLIOMA, mask))  # type: ignore[arg-type]
