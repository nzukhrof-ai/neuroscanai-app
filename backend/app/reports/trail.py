"""How a stored report was made, step by step, in plain words (D211).

Built from what is stored with the report, never by asking a model again. Steps are named by what
they do; the names of models and tools never appear (owner's rule), not even when a draft or a
reference text holds one. What an older report did not store says so, for that step only.
"""

from datetime import tzinfo

from app.cgvm.atlas import Side, label_value
from app.core.local_time import moment_text
from app.inference.contract import FactsCard, Hemisphere, Region, TumorLabel
from app.models import InputType
from app.reports.contract import (
    Certainty,
    ClaimCheck,
    ClaimEvidence,
    ClaimType,
    FallbackReason,
    Fate,
    Polarity,
    SentenceStatus,
    StoredReport,
)
from app.reports.excerpts import MODEL_NAMES
from app.reports.layout import CLOSING_SENTENCES, NOTE_2D, NOTE_2D_NO_TYPE
from app.reports.registry import checker_is_mock
from app.reports.review import Review, current_sentences, one_full_stop
from app.reports.type_words import NAMES
from app.reports.wording import claim_label, number, percent, shown_check
from app.schemas.reports import review_status, type_assessed
from app.schemas.scans import (
    StoredCanonical,
    analyzer_out,
    canonical_of,
    checks_disagree,
    runner_up,
    stored_card,
    uncertain_reason,
    whole_percent,
)
from app.schemas.trail import (
    ApprovalWarningOut,
    CheckedSentence,
    CheckStep,
    ClaimOut,
    DraftSentence,
    DraftStep,
    EditOut,
    Fact,
    FactsStep,
    FilterStep,
    FinalSentence,
    FinalStep,
    PassageOut,
    PassagesStep,
    RemovedByFilter,
    TrailOut,
)
from app.services.reports import OpenedReport

# Raw drafts (D200), the real check (D197) and passages (D211) are stored since this day.
RECORDED_FROM = "25 December 2026"
NOT_RECORDED = f"Not recorded for reports made before {RECORDED_FROM}."
GIVEN_WITH_PASSAGES = (
    "The report writer received these facts and the reference passages in step 2, never the image."
)
GIVEN_ONLY = "The report writer received these facts only, never the image."
GIVEN_FIXED = "This report was written with fixed sentences from these facts, never from the image."
IMAGE_AS_UPLOADED = "The uploaded image already had the form the checks need. It was not changed."
NO_PASSAGES_NEEDED = "No reference text was needed for this report."
# One line for steps 2 to 4 of a report with fixed sentences, by why it has them (D236). The page
# knows it by its first words and shows the three steps as one (report-trail.tsx).
FIXED_NO_WRITER = "Written from fixed sentences because the local AI writer was not available."
FIXED_NO_LIBRARY = "Written from fixed sentences because the reference library was not available."
FIXED_UNREADABLE = "Written from fixed sentences: the AI draft could not be read as a report."
FIXED_REFUSED = "Written from fixed sentences: the AI draft did not pass the safety checks."
FIXED_BY_DESIGN = "Written from fixed sentences: no AI draft was used for this report."
ALL_PASSED = "All sentences passed the safety filter."
CHECK_2D = "Location is checked on 3D scans; this 2D image shows type and outline."
CHECK_2D_NO_OUTLINE = "Location is checked on 3D scans; this is a single 2D image."
CHECK_NO_TUMOR = "No tumor was found, so there is no location or size to check."
NAME_LEFT_OUT = "[name left out]"

REMOVED_BECAUSE = {
    "duplicate": "It repeats another sentence of the report.",
    "disclaimer": "The app adds the safety notice itself.",
    "points to a dropped sentence": "It refers to a sentence that was removed.",
    "imaging detail": "It describes details of the image, which the report writer never saw.",
    "prompt wording replaced": "The app states this in its own fixed words.",
    "calls a 3D scan a 2D image": "It calls a 3D scan a 2D image.",
    "tumor type stated as fact (uncertain)": (
        "It states the tumor type as a fact, but the result is uncertain."
    ),
    "volume on a 2D image (the app's sentence)": (
        "The app states in its own fixed words what a 2D image gives about volume."
    ),
    "volume (the app's tumor core sentence)": (
        "The app states the measured volume in its own fixed sentence."
    ),
    "place or size without a tumor": "It names a place or a size, but no tumor was found.",
    "claim not on the facts card": "It says something that is not in the measured facts.",
    "not a valid sentence": "It is not one complete, readable sentence.",
    "not one valid sentence": "It is not one complete, readable sentence.",
    "the whole draft was not used (fixed sentences instead)": (
        "The whole draft was set aside and fixed sentences were used instead."
    ),
    "no tumor": "A report without a tumor has no background sentence.",
    "more than two": "At most two background sentences are kept.",
    "place word": "It names a place in the brain, which a background sentence never does.",
    # app/rag/checks.py background_problems
    "start": "It does not begin as a general sentence.",
    "no_id": "It does not say which reference passage it came from.",
    "bad_id": "It points to a reference passage that was not given.",
    "place_word": "It names a place in the brain, which a background sentence never does.",
    "unsupported_background": "The reference passage does not support it.",
    "loose_match": "It differs too much from the reference passage.",
    "qualifier_lost": "It leaves out a limiting word of the reference passage.",
    "refers_back": "The sentence it came from is about something said earlier in the paper.",
    "redefinition": "It defines a tumor type by itself.",
    "subject_mismatch": "It is about another tumor type than the reference passage.",
    "overgeneralised": "It claims more than the reference passage says.",
}
OTHER_REASON = "It did not follow the rules for report sentences."

_STATUS_WORDS = {
    SentenceStatus.VERIFIED: "Verified",
    SentenceStatus.CONTRADICTED: "Contradicted",
    SentenceStatus.CANNOT_VERIFY: "Cannot verify",
    SentenceStatus.NO_LOCATION_CLAIM: "Nothing to check",
}
_SIDES = {Hemisphere.LEFT: (Side.LEFT,), Hemisphere.RIGHT: (Side.RIGHT,)}


def _clean(text: str) -> str:
    return MODEL_NAMES.sub(NAME_LEFT_OUT, text)


def removed_because(reason: str | None) -> str:
    if reason in REMOVED_BECAUSE:
        return REMOVED_BECAUSE[reason]
    codes = (reason or "").split(", ")  # a background sentence may have several
    return " ".join(dict.fromkeys(REMOVED_BECAUSE.get(c, OTHER_REASON) for c in codes))


_FIXED_BECAUSE = {
    FallbackReason.MODEL_UNAVAILABLE: FIXED_NO_WRITER,
    FallbackReason.LIBRARY_UNAVAILABLE: FIXED_NO_LIBRARY,
    FallbackReason.INVALID_REPLY: FIXED_UNREADABLE,
    FallbackReason.INVALID_REPORT: FIXED_REFUSED,
}


def _fixed(content: StoredReport) -> str | None:
    """Why the report has fixed sentences; None when it was written by the language model. An older
    report whose draft was not stored has `writer_details`, so it is not taken for one."""
    if content.fallback is not None:
        return _FIXED_BECAUSE[content.fallback]
    if content.raw_draft is None and content.writer_details is None:
        return FIXED_BY_DESIGN
    return None


# ------------------------------------------------------------------------------ step 1


def _place(facts: FactsCard) -> list[Fact]:
    side = facts.hemisphere
    if side is None or facts.input_type is InputType.IMAGE_2D:  # 2D: one line instead (`limit`)
        return []
    if side is Hemisphere.CANNOT_VERIFY:
        return [Fact(label="Side and regions", value="Not measured for this scan")]
    words = {
        Hemisphere.LEFT: "Left hemisphere",
        Hemisphere.RIGHT: "Right hemisphere",
        Hemisphere.BILATERAL: "Both hemispheres",
        Hemisphere.MIDLINE: "Midline",
    }
    regions = ", ".join(r.value for r in facts.regions or [])
    return [
        Fact(label="Side", value=words[side]),
        *([Fact(label="Regions", value=regions[0].upper() + regions[1:])] if regions else []),
    ]


def _image_note(seen: StoredCanonical | None) -> str | None:
    """What was done to a 2D image before the checks (D258). None: it was analysed as uploaded."""
    if seen is None:
        return None
    done = [
        words
        for words, happened in (
            ("cut out of its frame", seen.frame_removed),
            ("cleared of text and marks", seen.marks_removed),
            (f"turned upright by {abs(seen.turned_degrees):.0f} degrees", seen.turned_degrees),
            ("centered on a black square", seen.moved),
            ("adjusted in brightness", seen.brightness_scaled),
        )
        if happened
    ]
    if not seen.changed or not done:
        return IMAGE_AS_UPLOADED
    listed = done[0] if len(done) == 1 else f"{', '.join(done[:-1])} and {done[-1]}"
    return f"Before the checks, the image was {listed}. The outline is shown on the original image."


def _facts_step(opened: OpenedReport, facts: FactsCard, content: StoredReport) -> FactsStep:
    analysis = opened.analysis
    details = analyzer_out(analysis)
    volumes, kind = details.volumes, facts.tumor_type
    two_d = facts.input_type is InputType.IMAGE_2D
    given = [Fact(label="Scan", value="Single 2D image" if two_d else "3D scan")]
    also: list[Fact] = []
    disagree = checks_disagree(analysis)
    if disagree:  # no type and no confidence is stated then (D191)
        given.append(Fact(label="Tumor type", value=disagree.headline))
        also.append(Fact(label="Outline", value=disagree.resembles))
    elif kind is not None:
        name = NAMES[kind.label]
        sure = f" ({whole_percent(kind.confidence)}% confidence)" if kind.confidence else ""
        given.append(Fact(label="Tumor type", value=name[0].upper() + name[1:] + sure))
        given.append(Fact(label="Certainty", value="Uncertain" if kind.uncertain else "Certain"))
        if kind.uncertain and kind.label is not TumorLabel.CANNOT_DETERMINE:
            second = runner_up(analysis)
            if second is not None:
                chance = f"{NAMES[second.label]} ({whole_percent(second.probability)}%)"
                also.append(Fact(label="Second most likely", value=chance[0].upper() + chance[1:]))
    given += _place(facts)
    if facts.volume_ml is not None:
        label = "Tumor core volume" if volumes else "Tumor volume"
        given.append(Fact(label=label, value=f"{number(facts.volume_ml)} mL"))
    reason = uncertain_reason(analysis)
    if kind is not None and kind.uncertain and reason:
        also.append(Fact(label="Why uncertain", value=reason))
    if volumes and facts.tumor_present:
        whole = f"{number(volumes.whole_tumor_ml)} mL"
        also.append(Fact(label="Whole tumor volume, with edema", value=whole))
    if details.outline_area_percent is not None:
        area = details.outline_area_percent
        shown = "Under 0.1%" if area < 0.1 else f"{area:.1f}%"
        also.append(Fact(label="Outlined area", value=f"{shown} of the image"))
    if details.location_note:
        also.append(Fact(label="Location", value=details.location_note))
    if _fixed(content):
        note = GIVEN_FIXED
    else:
        note = GIVEN_WITH_PASSAGES if facts.tumor_present else GIVEN_ONLY
    note_2d = _image_note(canonical_of(analysis)) if two_d else None
    limit = None
    if two_d and facts.tumor_present:
        limit = NOTE_2D if type_assessed(facts, disagree) else NOTE_2D_NO_TYPE
    return FactsStep(note=note, given=given, also_measured=also, image_note=note_2d, limit=limit)


# ------------------------------------------------------------------------------ steps 2 to 4


def _passages_step(facts: FactsCard, content: StoredReport) -> PassagesStep:
    report = content.report

    def used_for(source: str) -> list[str]:
        return [_clean(b.text) for b in report.background if b.source == source]

    fixed = _fixed(content)
    if fixed and not content.passages:
        return PassagesStep(note=fixed, passages=[])
    if not facts.tumor_present:
        return PassagesStep(note=NO_PASSAGES_NEEDED, passages=[])
    if content.passages is None:  # what was used is known, the other passages are not
        used = [
            PassageOut(
                title=_clean(d.title),
                year=d.year,
                page=d.page,
                excerpt=None,
                used_for=used_for(d.id),
            )
            for d in report.source_details
        ]
        return PassagesStep(note=NOT_RECORDED, passages=used)
    return PassagesStep(
        note=fixed or (None if content.passages else NO_PASSAGES_NEEDED),
        passages=[
            PassageOut(
                title=_clean(p.title),
                year=p.year,
                page=p.page,
                excerpt=_clean(p.excerpt) if p.excerpt else None,
                used_for=used_for(p.id),
            )
            for p in content.passages
        ],
    )


def _draft_step(content: StoredReport) -> DraftStep:
    raw, fixed = content.raw_draft, _fixed(content)
    if raw is None:
        return DraftStep(note=fixed or NOT_RECORDED, sentences=[], reply=None)
    return DraftStep(
        note=fixed,
        sentences=[DraftSentence(section=s.section, text=_clean(s.text)) for s in raw.sentences],
        reply=None if raw.sentences else _clean(raw.reply),
    )


def _filter_step(content: StoredReport) -> FilterStep:
    raw, fixed = content.raw_draft, _fixed(content)
    if raw is None or not raw.usable:
        return FilterStep(note=fixed or NOT_RECORDED, removed=[])
    removed = [
        RemovedByFilter(section=s.section, text=_clean(s.text), reason=removed_because(s.reason))
        for s in raw.sentences
        if s.fate is Fate.REMOVED
    ]
    return FilterStep(note=fixed or (None if removed else ALL_PASSED), removed=removed)


# ------------------------------------------------------------------------------ step 5


def _said(claim: ClaimCheck) -> str:
    negated = claim.polarity is Polarity.NEGATED
    if claim.type is ClaimType.LOCATION:
        side = claim.side.value if claim.side else ""
        if claim.region is None:
            text = side if claim.side is Hemisphere.MIDLINE else f"{side} hemisphere"
            text = "both hemispheres" if claim.side is Hemisphere.BILATERAL else text
        else:
            text = f"{side} {claim.region.value}".strip()
        text = f"not in the {text}" if negated else text
    elif claim.type is ClaimType.VOLUME:
        text = f"{'not ' if negated else ''}{number(claim.value_ml or 0)} mL"
    elif claim.type is ClaimType.SIZE:
        text = f"{'not ' if negated else ''}{number(claim.max_diameter_mm or 0)} mm across"
    else:
        text = "does not cross the midline" if negated else "crosses the midline"
    return f"{text}, worded as possible" if claim.certainty is Certainty.HEDGED else text


def _measured(ev: ClaimEvidence) -> list[str]:
    """The numbers a claim was compared with, or why there are none."""
    lines = []
    for region in ev.regions:
        name = f"{region.side} {region.region.value}" if region.side else region.region.value
        share = percent(region.fraction) if region.fraction else "None"
        lines.append(f"{share[0].upper()}{share[1:]} of the tumor is in the {name}.")
    if ev.sides:
        left, right = percent(ev.sides.left_fraction), percent(ev.sides.right_fraction)
        lines.append(f"{left} of the tumor is left of the midline, {right} right of it.")
        if ev.sides.midline_structure_fraction > 0:
            share = percent(ev.sides.midline_structure_fraction)
            lines.append(f"{share[0].upper()}{share[1:]} of it is in midline structures.")
    if ev.measured_ml is not None:
        part = "Tumor core" if ev.measured_part == "tumor_core" else "Tumor outline"
        line = f"{part}: {number(ev.measured_ml)} mL"
        if ev.accepted_min_ml is not None and ev.accepted_max_ml is not None:
            low, high = number(ev.accepted_min_ml), number(ev.accepted_max_ml)
            line += f". {low} to {high} mL counts as a match"
        lines.append(line + ".")
    if ev.diameter_3d_mm is not None:
        line = f"Largest diameter: {number(ev.diameter_3d_mm)} mm"
        if ev.axial_diameter_mm is not None:
            line += f", {number(ev.axial_diameter_mm)} mm within one slice"
        lines.append(line + ".")
    return lines or [ev.note]


def _atlas_labels(claim: ClaimCheck, facts: FactsCard) -> list[int]:
    """The named place on the region map, when the outline was really compared with it."""
    ev = claim.evidence
    if claim.type is not ClaimType.LOCATION or ev is None or facts.mask_file is None:
        return []
    if not ev.regions and not ev.sides:
        return []
    sides = _SIDES.get(claim.side, tuple(Side)) if claim.side else tuple(Side)
    if claim.region is not None:
        return [label_value(claim.region, side) for side in sides]
    if claim.side not in _SIDES:  # both sides or the midline: no single area to colour
        return []
    return [label_value(region, side) for region in Region for side in sides]


def _check_step(facts: FactsCard, content: StoredReport) -> CheckStep:
    if not facts.tumor_present:
        return CheckStep(note=CHECK_NO_TUMOR, sentences=[])
    if facts.input_type is InputType.IMAGE_2D:
        note = CHECK_2D if facts.mask_file else CHECK_2D_NO_OUTLINE
        return CheckStep(note=note, sentences=[])
    if checker_is_mock(content.checker):
        return CheckStep(note=NOT_RECORDED, sentences=[])
    out = []
    for sentence in current_sentences(content):  # the AI's own sentences, before any edit
        if sentence.original in CLOSING_SENTENCES or sentence.check is None:
            continue
        shown = shown_check(sentence.original, sentence.check)
        out.append(
            CheckedSentence(
                section=sentence.section,
                text=_clean(sentence.original),
                status=shown.status,
                label=shown.label,
                reason=shown.reason,
                claims=[
                    ClaimOut(
                        quote=sentence.original[c.start : c.end],
                        said=_said(c),
                        status=c.status,
                        label=claim_label(c),
                        measured=_measured(c.evidence) if c.evidence else [],
                        atlas_labels=_atlas_labels(c, facts),
                    )
                    for c in sentence.check.claims
                ],
            )
        )
    return CheckStep(note=None, sentences=out)


# ------------------------------------------------------------------------------ step 6


_CHOICES = {"approved": "Approved anyway", "went_back": "Went back", None: "No answer"}


def _status_word(status: SentenceStatus | None) -> str:
    return _STATUS_WORDS[status] if status else "Removed"


def _final_step(content: StoredReport, review: Review, zone: tzinfo) -> FinalStep:
    sentences = []
    old = review.wording < 2  # approved before D236: as it was approved
    for s in current_sentences(content, review.edits):
        if s.original in CLOSING_SENTENCES:
            continue
        sentences.append(
            FinalSentence(
                section=s.section,
                text=s.text if s.text is None or s.changed or old else one_full_stop(s.text),
                original=s.original if s.changed else None,
                status=s.check.status if s.check else None,
                label=shown_check(s.text, s.check).label if s.text and s.check else None,
            )
        )
    history = [
        EditOut(
            number=e.number,
            at=moment_text(e.at, zone),
            by=review.editor or "",
            section=e.section,
            old=e.text.old,
            new=e.text.new,
            status_before=_status_word(e.status_before),
            status_after=_status_word(e.status_after),
            warnings=e.text.warnings,
        )
        for e in review.edits
    ]
    warned = [
        ApprovalWarningOut(
            at=moment_text(w.at, zone),
            by=review.editor or "",
            warnings=w.texts,
            choice=_CHOICES[w.choice],
        )
        for w in review.approval_warnings
    ]
    return FinalStep(
        status=review_status(review, zone),
        sentences=sentences,
        history=history,
        approval_warnings=warned,
    )


def trail_out(opened: OpenedReport, zone: tzinfo) -> TrailOut:
    """Raises ValueError if the result behind the report cannot be read."""
    content, facts = opened.content, stored_card(opened.analysis.facts)
    if content is None or facts is None:
        raise ValueError("no finished report, or no result behind it")
    return TrailOut(
        facts=_facts_step(opened, facts, content),
        passages=_passages_step(facts, content),
        draft=_draft_step(content),
        safety_filter=_filter_step(content),
        check=_check_step(facts, content),
        final=_final_step(content, opened.review, zone),
    )
