"""The facts card: the one result every analysis produces (CLAUDE.md), mock and real models alike.

Two models:
- Finding: what an analyzer reports. It crosses the process boundary from the sandboxed child, so
  it is strict (no type coercion, unknown fields refused, closed lists of values).
- FactsCard: what is stored and returned. Built only by `build_facts_card`, which applies the rules
  that do not depend on the model: the "uncertain" threshold, 2D images (hemisphere cannot be
  verified, no regions, no volume), files without a recorded orientation (no side, no regions;
  the volume stays), 3D studies without a usable T2 (the same, and always uncertain, D184),
  "no tumor", "cannot determine" (a 2D tumor that could not be outlined has no type, D186) and
  "not a brain MRI". The card checks the same
  rules itself, so an inconsistent card cannot be made by any route.

Everything the report-writing LLM will later see (SECURITY.md section 13) comes from here, so no
free text is allowed: labels, hemispheres and regions are fixed lists.
"""

import uuid
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models import InputType

# CLAUDE.md: confidence below this marks the result "uncertain". The live value is the
# UNCERTAIN_THRESHOLD setting; this is its default.
DEFAULT_UNCERTAIN_THRESHOLD = 0.70

MAX_REGIONS = 8
MAX_VOLUME_ML = 5000.0  # far above any brain; a bigger number is a broken model, not a finding
MASK_FILE_PATTERN = r"^masks/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.nii\.gz$"

_STRICT = ConfigDict(strict=True, extra="forbid", frozen=True)

Confidence = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
VolumeMl = Annotated[float, Field(ge=0.0, le=MAX_VOLUME_ML, allow_inf_nan=False)]
MaskFile = Annotated[str, Field(pattern=MASK_FILE_PATTERN)]


class TumorLabel(StrEnum):
    GLIOMA = "glioma"
    MENINGIOMA = "meningioma"
    PITUITARY = "pituitary"
    NO_TUMOR = "no_tumor"
    # 2D only (D186): a tumor is suspected but could not be outlined, so its type is not given.
    # Never a model's class; its confidence is null and it is always uncertain.
    CANNOT_DETERMINE = "cannot_determine"


class Hemisphere(StrEnum):
    LEFT = "left"
    RIGHT = "right"
    BILATERAL = "bilateral"
    MIDLINE = "midline"
    CANNOT_VERIFY = "cannot_verify"


class Region(StrEnum):
    FRONTAL_LOBE = "frontal lobe"
    PARIETAL_LOBE = "parietal lobe"
    TEMPORAL_LOBE = "temporal lobe"
    OCCIPITAL_LOBE = "occipital lobe"
    INSULA = "insula"
    BASAL_GANGLIA = "basal ganglia"
    THALAMUS = "thalamus"
    CORPUS_CALLOSUM = "corpus callosum"
    VENTRICLES = "ventricles"
    BRAINSTEM = "brainstem"
    CEREBELLUM = "cerebellum"
    SELLAR_REGION = "sellar region"


# The words that name a region in a report sentence. Together with Region this is the only list of
# regions in the code: the report writer takes its names from Region, the report check finds them
# with these words (D108, D131). A test checks that every region is here. "frontal" stands for
# frontal lobe, region, cortex and convexity alike; the claim extractor (app/reports/claims.py)
# leaves out the uses that are not the brain region (frontal horn, frontal sinus).
REGION_WORDS: dict[Region, tuple[str, ...]] = {
    Region.FRONTAL_LOBE: ("frontal",),
    Region.PARIETAL_LOBE: ("parietal",),
    Region.TEMPORAL_LOBE: ("temporal",),
    Region.OCCIPITAL_LOBE: ("occipital",),
    Region.INSULA: ("insula", "insular"),
    Region.BASAL_GANGLIA: (
        "basal ganglia",
        "basal ganglion",
        "putamen",
        "putaminal",
        "caudate nucleus",
        "caudate",
        "globus pallidus",
        "lentiform nucleus",
    ),
    Region.THALAMUS: ("thalamus", "thalamic", "thalami"),
    Region.CORPUS_CALLOSUM: ("corpus callosum", "callosal", "splenium", "genu"),
    Region.VENTRICLES: (
        "lateral ventricle",
        "lateral ventricles",
        "third ventricle",
        "fourth ventricle",
        "ventricle",
        "ventricles",
        "ventricular",
        "intraventricular",
    ),
    Region.BRAINSTEM: (
        "brainstem",
        "brain stem",
        "pons",
        "pontine",
        "midbrain",
        "medulla oblongata",
        "medulla",
    ),
    Region.CEREBELLUM: ("cerebellum", "cerebellar", "vermis"),
    Region.SELLAR_REGION: (
        "sella turcica",
        "sella",
        "sellar",
        "suprasellar",
        "intrasellar",
        "pituitary fossa",
    ),
}

# Word parts that join two lobes into one word ("frontoparietal", "temporo-occipital"): each part
# names its own region, with the same side.
REGION_PREFIXES: dict[str, Region] = {
    "fronto": Region.FRONTAL_LOBE,
    "parieto": Region.PARIETAL_LOBE,
    "temporo": Region.TEMPORAL_LOBE,
    "occipito": Region.OCCIPITAL_LOBE,
}

# Structures in the middle of the brain: a left or right side is never paired with them, only
# "midline".
MIDLINE_WORDS: tuple[str, ...] = (
    *REGION_WORDS[Region.CORPUS_CALLOSUM],
    *REGION_WORDS[Region.BRAINSTEM],
    *REGION_WORDS[Region.SELLAR_REGION],
    "vermis",
    "third ventricle",
    "fourth ventricle",
)


class InvalidFindingError(ValueError):
    """An analyzer's finding breaks the contract (for example a tumor without a mask)."""


class Finding(BaseModel):
    """What an analyzer found, before the contract's rules are applied."""

    model_config = _STRICT

    is_brain_mri: bool
    label: TumorLabel | None = None
    confidence: Confidence | None = None
    hemisphere: Hemisphere | None = None
    regions: tuple[Region, ...] = Field(default=(), max_length=MAX_REGIONS)
    volume_ml: VolumeMl | None = None
    # The analyzer's own checks disagree (D187): uncertain, whatever the confidence.
    always_uncertain: bool = False


class TumorType(BaseModel):
    model_config = _STRICT

    label: TumorLabel
    confidence: Confidence | None  # null exactly when the type cannot be determined (D186)
    uncertain: bool

    @model_validator(mode="after")
    def _confidence_and_label(self) -> Self:
        undetermined = self.label is TumorLabel.CANNOT_DETERMINE
        if undetermined != (self.confidence is None):
            raise ValueError("confidence is null exactly for cannot_determine")
        if undetermined and not self.uncertain:
            raise ValueError("cannot_determine is always uncertain")
        return self


class FactsCard(BaseModel):
    """Every key is always present (null when it does not apply), in the order of CLAUDE.md."""

    model_config = _STRICT

    input_type: InputType
    is_brain_mri: bool
    tumor_present: bool | None
    tumor_type: TumorType | None
    hemisphere: Hemisphere | None
    regions: Annotated[list[Region], Field(max_length=MAX_REGIONS)] | None
    volume_ml: VolumeMl | None
    mask_file: MaskFile | None

    @model_validator(mode="after")
    def _rules(self) -> Self:
        after_gate = (
            self.tumor_present,
            self.tumor_type,
            self.hemisphere,
            self.regions,
            self.volume_ml,
            self.mask_file,
        )
        if not self.is_brain_mri:
            if any(value is not None for value in after_gate):
                raise ValueError("not a brain MRI: every field after is_brain_mri must be null")
            return self
        if self.tumor_present is None or self.tumor_type is None or self.regions is None:
            raise ValueError("a brain MRI needs tumor_present, tumor_type and regions")
        if len(set(self.regions)) != len(self.regions):
            raise ValueError("regions must not repeat")
        if self.tumor_present != (self.tumor_type.label is not TumorLabel.NO_TUMOR):
            raise ValueError("tumor_present must match the label")
        if not self.tumor_present:
            if (self.hemisphere, self.volume_ml, self.mask_file) != (None, None, None):
                raise ValueError("no tumor: hemisphere, volume_ml and mask_file must be null")
            if self.regions:
                raise ValueError("no tumor: regions must be empty")
            return self
        if self.hemisphere is None:
            raise ValueError("a tumor needs a hemisphere")
        if self.tumor_type.label is TumorLabel.CANNOT_DETERMINE and (
            self.input_type is not InputType.IMAGE_2D or self.mask_file is not None
        ):
            raise ValueError("cannot_determine: only for a 2D image without an outline")
        if self.mask_file is None and self.input_type is not InputType.IMAGE_2D:
            # A 2D image may have none: a tumor that could not be outlined (D186), and results
            # from before 2D outlines existed (D155).
            raise ValueError("a tumor in a 3D volume needs a mask")
        if self.input_type is InputType.IMAGE_2D:
            if self.hemisphere is not Hemisphere.CANNOT_VERIFY or self.volume_ml is not None:
                raise ValueError("2D image: hemisphere is cannot_verify and volume_ml is null")
            if self.regions:
                raise ValueError("2D image: regions must be empty")
        elif self.volume_ml is None:
            raise ValueError("a tumor in a 3D volume needs volume_ml")
        elif self.hemisphere is Hemisphere.CANNOT_VERIFY and self.regions:
            raise ValueError("hemisphere is cannot_verify: regions must be empty")
        return self


def mask_file_name(mask_id: uuid.UUID) -> str:
    """The name the facts card uses for a stored mask. A reference to the stored_files row with
    this id, never a path on disk (files are stored encrypted under random names)."""
    return f"masks/{mask_id}.nii.gz"


def build_facts_card(
    input_type: InputType,
    finding: Finding,
    *,
    mask_id: uuid.UUID | None,
    uncertain_threshold: float,
    orientation_missing: bool,
    t2_unusable: bool = False,
) -> FactsCard:
    """Apply the contract's rules to a finding. `mask_id` is given only when a tumor was found,
    and must be for a tumor in a 3D volume (a 2D image may have none, D155, D186).
    `orientation_missing` says that the file does not record its orientation; `t2_unusable` that
    a 3D study had no T2 or an empty one, so its outline may be in the wrong place (D184). Raises
    InvalidFindingError if the finding cannot make a valid card."""
    if not finding.is_brain_mri:
        if mask_id is not None:
            raise InvalidFindingError("a mask for a scan that is not a brain MRI")
        return FactsCard(
            input_type=input_type,
            is_brain_mri=False,
            tumor_present=None,
            tumor_type=None,
            hemisphere=None,
            regions=None,
            volume_ml=None,
            mask_file=None,
        )
    undetermined = finding.label is TumorLabel.CANNOT_DETERMINE
    if finding.label is None or undetermined != (finding.confidence is None):
        raise InvalidFindingError("a brain MRI finding needs a label and its confidence")

    tumor_type = TumorType(
        label=finding.label,
        confidence=finding.confidence,
        uncertain=t2_unusable
        or finding.always_uncertain
        or finding.confidence is None
        or finding.confidence < uncertain_threshold,
    )
    regions: list[Region]
    if finding.label is TumorLabel.NO_TUMOR:
        if mask_id is not None:
            raise InvalidFindingError("a mask for a scan without a tumor")
        hemisphere, regions, volume_ml, mask_file = None, [], None, None
    else:
        if mask_id is None and input_type is not InputType.IMAGE_2D:
            raise InvalidFindingError("a tumor without a mask")
        # A 2D tumor may come without an outline (D155, D186): mask_file is then null.
        mask_file = mask_file_name(mask_id) if mask_id is not None else None
        if input_type is InputType.IMAGE_2D:
            # Any 2D image, a single DICOM slice included (D70): a side or a lobe cannot be
            # checked against one slice, so neither is claimed; no volume either.
            hemisphere, regions, volume_ml = Hemisphere.CANNOT_VERIFY, [], None
        elif orientation_missing or t2_unusable:
            # Without an orientation, left/right, front/back and up/down are all a guess (D104); a
            # size is not. Without a T2 the outline may be in the wrong place; the volume stays,
            # with a warning (D184).
            hemisphere, regions = Hemisphere.CANNOT_VERIFY, []
            volume_ml = finding.volume_ml
        else:
            hemisphere, regions = finding.hemisphere, list(finding.regions)
            volume_ml = finding.volume_ml
    try:
        return FactsCard(
            input_type=input_type,
            is_brain_mri=True,
            tumor_present=finding.label is not TumorLabel.NO_TUMOR,
            tumor_type=tumor_type,
            hemisphere=hemisphere,
            regions=regions,
            volume_ml=volume_ml,
            mask_file=mask_file,
        )
    except ValueError as exc:  # pydantic's ValidationError is a ValueError
        raise InvalidFindingError("the finding breaks the facts card rules") from exc
