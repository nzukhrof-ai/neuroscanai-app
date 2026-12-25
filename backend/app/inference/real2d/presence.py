"""Is there a tumor? Two independent checks, compared (D187): cls4, which looks at the whole image,
and the outline.

    cls4 tumor,    outline     -> the type from the outlined tumor
    cls4 tumor,    no outline  -> a tumor is suspected, its type cannot be determined (uncertain)
    cls4 no tumor, outline     -> the type from the outlined tumor, always uncertain: they disagree
    cls4 no tumor, no outline  -> no tumor, with cls4's confidence

cls4 answers only this question; its own guess of the type is kept for the audit log and the export.
"""

from enum import StrEnum

# cls4 says "tumor" from this probability (1 - its probability of no tumor).
TUMOR_FROM = 0.5
# The largest outlined piece must cover at least this much of the image to count (D187): below the
# smallest outline of a real tumor in the trial (0.267% of the image; 8 images only). It removes
# specks, not every false outline: one of the trial's two no-tumor images gets 1.26%, and only the
# comparison with cls4 catches that.
MIN_OUTLINE_PERCENT = 0.1


class Presence(StrEnum):
    """Stored with the result (analyses.model_details), and the reason the page gives."""

    BOTH_TUMOR = "both_tumor"
    NOT_OUTLINED = "not_outlined"
    CHECKS_DISAGREE = "checks_disagree"
    BOTH_NO_TUMOR = "both_no_tumor"


def cross_check(tumor_probability: float, largest_outline_percent: float) -> Presence:
    tumor = tumor_probability >= TUMOR_FROM
    outlined = largest_outline_percent >= MIN_OUTLINE_PERCENT
    if tumor:
        return Presence.BOTH_TUMOR if outlined else Presence.NOT_OUTLINED
    return Presence.CHECKS_DISAGREE if outlined else Presence.BOTH_NO_TUMOR
