"""The Report trail: how a report was made, in six steps (D211). Written in plain words by
app/reports/trail.py; no model or tool is ever named here."""

from typing import Literal

from pydantic import BaseModel

from app.reports.contract import SentenceStatus
from app.reports.review import Section


class Fact(BaseModel):
    label: str
    value: str


class FactsStep(BaseModel):
    note: str
    given: list[Fact]  # what the report writer received
    also_measured: list[Fact]  # beside it, never given to the report writer
    # Set when the models got a converted image (GET /scans/{id}/canonical, D258): what was changed.
    image_note: str | None
    limit: str | None  # what a single 2D image cannot give, instead of empty rows (D245)


class PassageOut(BaseModel):
    title: str
    year: int
    page: int
    excerpt: str | None
    used_for: list[str]  # the background sentences taken from it; empty: not used


class PassagesStep(BaseModel):
    note: str | None
    passages: list[PassageOut]


class DraftSentence(BaseModel):
    section: Literal["findings", "impression", "background"]
    text: str


class DraftStep(BaseModel):
    note: str | None
    sentences: list[DraftSentence]
    reply: str | None  # the whole answer, only when no sentences could be read from it


class RemovedByFilter(DraftSentence):
    reason: str


class FilterStep(BaseModel):
    note: str | None
    removed: list[RemovedByFilter]


class ClaimOut(BaseModel):
    """One thing a sentence says that was compared with the outline."""

    quote: str  # the words in the sentence
    said: str
    status: SentenceStatus
    label: str
    measured: list[str]  # the numbers, one line each
    # The label values of the named place in the region map (GET /scans/atlas-regions), to colour
    # it on a slice; empty when no place is named or there is nothing to show.
    atlas_labels: list[int]


class CheckedSentence(BaseModel):
    section: Section
    text: str
    status: SentenceStatus
    label: str
    reason: str | None
    claims: list[ClaimOut]


class CheckStep(BaseModel):
    note: str | None
    sentences: list[CheckedSentence]


class FinalSentence(BaseModel):
    section: Section
    text: str | None  # null: removed by the clinician
    original: str | None  # the AI's sentence, only when it was changed or removed
    status: SentenceStatus | None
    label: str | None


class EditOut(BaseModel):
    number: int
    at: str
    by: str
    section: Section
    old: str | None
    new: str | None
    status_before: str
    status_after: str
    warnings: list[str]


class ApprovalWarningOut(BaseModel):
    """An edit contradicted the analysis when the report was to be approved (D247)."""

    at: str
    by: str
    warnings: list[str]
    choice: str


class FinalStep(BaseModel):
    status: str  # "AI draft, not yet reviewed" or who approved it
    sentences: list[FinalSentence]
    history: list[EditOut]
    approval_warnings: list[ApprovalWarningOut]


class TrailOut(BaseModel):
    facts: FactsStep
    passages: PassagesStep
    draft: DraftStep
    safety_filter: FilterStep
    check: CheckStep
    final: FinalStep
