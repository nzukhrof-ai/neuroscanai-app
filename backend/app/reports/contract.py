"""The report format, shared with the RAG work package (docs/api.md, D106, D165).

    {"findings": [sentences], "impression": [sentences], "sources": [chunk ids], "model": "<name>",
     "background": [{"text": sentence, "source": chunk id}],
     "source_details": [{"id": chunk id, "title": text, "year": number, "page": number}]}

`background` (at most 2 general sentences from the reference library, each from one source) and
`source_details` were added in D165; both are empty for reports written before, and for the mock
writer. A background sentence gets no status: it is general knowledge about the tumor type and
never names a side, hemisphere, lobe or region (checked in app/reports/build.py).

One sentence per item, because each item gets one status: two sentences in one item could hide a
contradicted one behind a verified one. A writer's output is untrusted text (an LLM in Phase 3),
so it is checked here before anything is stored, and it is always shown as plain text.

The statuses are kept beside the report, never inside it, so the writer's format stays as agreed.
"""

import re
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app.inference.contract import Hemisphere, Region

_STRICT = ConfigDict(strict=True, extra="forbid", frozen=True)

MAX_SENTENCE = 500
MAX_FINDINGS = 30
MAX_IMPRESSION = 10
MAX_SOURCES = 50
MAX_CLAIMS = 40
MAX_BACKGROUND = 2
MAX_TITLE = 300

# A sentence end followed by the start of another one. "24.1 ml" and "approx. 24 ml" do not match.
_SECOND_SENTENCE = re.compile(r"[.!?][\"')\]]*\s+[\"'(\[]*[A-Z]")


def _one_sentence(text: str) -> str:
    if text != text.strip() or not text.isprintable():  # isprintable: no line breaks or controls
        raise ValueError("a sentence has no line breaks, control characters or outer spaces")
    if _SECOND_SENTENCE.search(text):
        raise ValueError("one sentence per item")
    return text


Sentence = Annotated[
    str, Field(min_length=1, max_length=MAX_SENTENCE), AfterValidator(_one_sentence)
]
ChunkId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:/#-]+$")]
ModelName = Annotated[str, Field(min_length=1, max_length=64)]


def _plain_title(text: str) -> str:
    if text != text.strip() or not text.isprintable():
        raise ValueError("a title has no line breaks, control characters or outer spaces")
    return text


class SourceDetail(BaseModel):
    """Where a passage comes from: the paper's title and year and the page of the passage."""

    model_config = _STRICT

    id: ChunkId
    title: Annotated[str, Field(min_length=1, max_length=MAX_TITLE), AfterValidator(_plain_title)]
    year: Annotated[int, Field(ge=1900, le=2100)]
    page: Annotated[int, Field(ge=1, le=10_000)]


class BackgroundSentence(BaseModel):
    """One general sentence from the reference library and the passage it came from."""

    model_config = _STRICT

    text: Sentence
    source: ChunkId


class Report(BaseModel):
    """What a writer returns. The four original keys, and the two of D165, empty by default."""

    model_config = _STRICT

    findings: Annotated[list[Sentence], Field(min_length=1, max_length=MAX_FINDINGS)]
    impression: Annotated[list[Sentence], Field(min_length=1, max_length=MAX_IMPRESSION)]
    sources: Annotated[list[ChunkId], Field(max_length=MAX_SOURCES)]
    model: ModelName
    background: Annotated[list[BackgroundSentence], Field(max_length=MAX_BACKGROUND)] = []
    source_details: Annotated[list[SourceDetail], Field(max_length=MAX_SOURCES)] = []

    @model_validator(mode="after")
    def _every_background_sentence_has_its_source(self) -> Self:
        detailed = [d.id for d in self.source_details]
        if len(set(detailed)) != len(detailed):
            raise ValueError("a source is listed twice")
        if any(i not in self.sources for i in detailed):
            raise ValueError("source details are given only for listed sources")
        if any(b.source not in detailed for b in self.background):
            raise ValueError("every background sentence needs the details of its source")
        return self

    def sentences(self) -> list[str]:
        """The sentences that get a status; background sentences get none."""
        return [*self.findings, *self.impression]

    def source_of(self, sentence: BackgroundSentence) -> SourceDetail:
        return next(d for d in self.source_details if d.id == sentence.source)


class SentenceStatus(StrEnum):
    """About the claims in a sentence (side, region, volume, size, midline crossing; D131), nothing
    else. With several claims the worst status wins: contradicted, then cannot verify, then
    verified (D115). Each claim also keeps its own status (ClaimCheck)."""

    VERIFIED = "verified"  # "Location verified": matches the tumor outline
    CONTRADICTED = "contradicted"  # "Location contradicted"
    CANNOT_VERIFY = "cannot_verify"  # there is a claim, but nothing to compare it with
    NO_LOCATION_CLAIM = "no_location_claim"  # no claim at all; shown as a dash


class ClaimType(StrEnum):
    LOCATION = "location"  # a side, a region, or both
    VOLUME = "volume"  # in millilitres
    SIZE = "size"  # the largest diameter, in millimetres
    MIDLINE_CROSSING = "midline_crossing"


class Polarity(StrEnum):
    AFFIRMED = "affirmed"
    NEGATED = "negated"  # "no extension into the insula"


class Certainty(StrEnum):
    DEFINITE = "definite"
    HEDGED = "hedged"  # "possible involvement of the insula"


class Claim(BaseModel):
    """One checkable statement in one sentence, found by the claim extractor
    (app/reports/claims.py). `start` and `end` are the character offsets of the words it was read
    from: sentence[start:end]."""

    model_config = _STRICT

    type: ClaimType
    side: Hemisphere | None = None
    region: Region | None = None
    value_ml: float | None = None
    max_diameter_mm: float | None = None
    polarity: Polarity
    certainty: Certainty
    start: Annotated[int, Field(ge=0, lt=MAX_SENTENCE)]
    end: Annotated[int, Field(gt=0, le=MAX_SENTENCE)]

    @model_validator(mode="after")
    def _fields_match_the_type(self) -> Self:
        if self.start >= self.end:
            raise ValueError("a claim's span is not empty")
        if self.side is Hemisphere.CANNOT_VERIFY:
            raise ValueError("a sentence names a side, never 'cannot verify'")
        has = (
            self.side is not None or self.region is not None,
            self.value_ml is not None,
            self.max_diameter_mm is not None,
        )
        wanted = {
            ClaimType.LOCATION: (True, False, False),
            ClaimType.VOLUME: (False, True, False),
            ClaimType.SIZE: (False, False, True),
            ClaimType.MIDLINE_CROSSING: (False, False, False),
        }[self.type]
        if has != wanted:
            raise ValueError(f"a {self.type.value} claim has the wrong fields")
        for value in (self.value_ml, self.max_diameter_mm):
            if value is not None and not (0 <= value < 100_000):
                raise ValueError("a measurement is out of range")
        return self


Share = Annotated[float, Field(ge=0, le=1)]
Millilitres = Annotated[float, Field(ge=0, lt=100_000)]
Millimetres = Annotated[float, Field(ge=0, lt=100_000)]
Zone = Literal["involved", "not_involved", "uncertain"]


class RegionEvidence(BaseModel):
    """How much of the measured tumor lies in one region, on one side or both (D140).

    distance_mm: from the tumor voxels outside the region to its nearest voxel; None with
    farther_than_mm set means farther than the search reached."""

    model_config = _STRICT

    region: Region
    side: Literal["left", "right"] | None  # None: both sides together
    zone: Zone
    fraction: Share
    volume_ml: Millilitres
    filled_fraction: Share  # part of fraction in voxels filled from the nearest region (D138)
    distance_mm: Millimetres | None
    farther_than_mm: Millimetres | None = None


class SideEvidence(BaseModel):
    """The tumor's split at the midsagittal plane and the side it gives (D140)."""

    model_config = _STRICT

    side: Hemisphere
    left_fraction: Share
    right_fraction: Share
    left_ml: Millilitres
    right_ml: Millilitres
    midline_structure_fraction: Share
    distance_to_plane_mm: Millimetres  # from the larger side's voxels to the plane
    # For a denied hemisphere ("no extension into the right hemisphere"): its zone (D143).
    named_zone: Zone | None = None


class ClaimEvidence(BaseModel):
    """What the real checker (CGVM) compared a claim with. Filled only by it; None for the mock
    checker and for reports checked before it existed (D143)."""

    model_config = _STRICT

    note: Annotated[str, Field(min_length=1, max_length=MAX_SENTENCE)]
    measured_part: Literal["tumor_core", "whole_tumor"] | None = None
    part_note: Annotated[str, Field(max_length=MAX_SENTENCE)] | None = None
    orientation_known: bool | None = None
    regions: Annotated[list[RegionEvidence], Field(max_length=2)] = []
    sides: SideEvidence | None = None
    measured_ml: Millilitres | None = None
    accepted_min_ml: Millilitres | None = None
    accepted_max_ml: Millilitres | None = None
    axial_diameter_mm: Millimetres | None = None
    diameter_3d_mm: Millimetres | None = None
    accepted_min_mm: Millimetres | None = None
    accepted_max_mm: Millimetres | None = None
    midline_crossing: Literal["yes", "no", "uncertain"] | None = None
    outside_atlas_fraction: Share | None = None
    filled_fraction: Share | None = None


class ClaimCheck(Claim):
    """A claim with the status the checker gave it."""

    status: SentenceStatus
    evidence: ClaimEvidence | None = None


class SentenceCheck(BaseModel):
    """`claims` is empty for reports checked before claims were stored (D132)."""

    model_config = _STRICT

    status: SentenceStatus
    evidence: Annotated[str, Field(min_length=1, max_length=MAX_SENTENCE)]
    claims: Annotated[list[ClaimCheck], Field(max_length=MAX_CLAIMS)] = []


class Checks(BaseModel):
    """One check per sentence, in the order of the report."""

    model_config = _STRICT

    findings: list[SentenceCheck]
    impression: list[SentenceCheck]


class FallbackReason(StrEnum):
    """Why the LLM writer handed the report to the fixed-sentence writer (D163, D165)."""

    MODEL_UNAVAILABLE = "model_unavailable"  # Ollama down, refused, timed out or replied an error
    INVALID_REPLY = "invalid_reply"  # no valid JSON, twice
    INVALID_REPORT = "invalid_report"  # the model's text could not be made into a valid report
    LIBRARY_UNAVAILABLE = "library_unavailable"  # the reference library index is missing or wrong


class WriterDetails(BaseModel):
    """How an LLM report was made, so anyone can show which prompt and models wrote it (D162)."""

    model_config = _STRICT

    llm_model: ModelName
    embed_model: ModelName
    prompt_fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{12}$")]
    seed: int | None  # None for a fallback report


MAX_RAW_SENTENCE = 4000
MAX_RAW_SENTENCES = 200
MAX_REPLY = 100_000


class Fate(StrEnum):
    KEPT = "kept"  # in the report as written, apart from a period at the end
    REWORDED = "reworded"  # in the report in other words: "It is ..." -> "The tumor is ..."
    REMOVED = "removed"


class RawSentence(BaseModel):
    """One sentence as the language model wrote it, before the app's rules, and what became of it.
    Untrusted text that never passed the report's rules: never shown as a report."""

    model_config = _STRICT

    section: Literal["findings", "impression", "background"]
    text: Annotated[str, Field(max_length=MAX_RAW_SENTENCE)]
    fate: Fate
    reason: Annotated[str, Field(max_length=MAX_SENTENCE)] | None = None  # why it was removed
    final: Annotated[str, Field(max_length=MAX_SENTENCE)] | None = None  # its words in the report
    # The checker's result. None: background (general knowledge), or a sentence that cannot be read
    # for claims (over 500 characters, or an impossible number).
    check: SentenceCheck | None = None

    @model_validator(mode="after")
    def _a_reason_exactly_when_removed(self) -> Self:
        if (self.fate is Fate.REMOVED) != (self.reason is not None):
            raise ValueError("a removed sentence has a reason, a used one has none")
        if (self.fate is Fate.REMOVED) != (self.final is None):
            raise ValueError("a used sentence has its final words, a removed one has none")
        return self


class RawDraft(BaseModel):
    """What the language model really answered (D200). For the thesis and the later Report trail
    page; inside the encrypted report file only, never in a log or in the page's answer."""

    model_config = _STRICT

    reply: Annotated[str, Field(max_length=MAX_REPLY)]  # the last reply, as text
    usable: bool  # False: not the JSON that was asked for, so there are no sentences
    retried: bool
    sentences: Annotated[list[RawSentence], Field(max_length=MAX_RAW_SENTENCES)] = []
    sentences_left_out: Annotated[int, Field(ge=0)] = 0  # over MAX_RAW_SENTENCES


MAX_PASSAGES = 10
MAX_EXCERPT = 200  # about two lines on the page; the whole passage is never stored


class RetrievedPassage(BaseModel):
    """One passage the report writer was given (D211): where it is from and a short excerpt. `id`
    matches BackgroundSentence.source."""

    model_config = _STRICT

    id: ChunkId
    title: Annotated[str, Field(min_length=1, max_length=MAX_TITLE), AfterValidator(_plain_title)]
    year: Annotated[int, Field(ge=1900, le=2100)]
    page: Annotated[int, Field(ge=1, le=10_000)]
    excerpt: Annotated[str, Field(max_length=MAX_EXCERPT)] | None = None


class StoredReport(BaseModel):
    """The content of the encrypted report file."""

    model_config = _STRICT

    report: Report
    checks: Checks
    checker: ModelName
    # The mock writer named a wrong side on purpose. Never a real error (D109).
    test_fault: bool
    # Set when the fixed-sentence writer stood in for the LLM writer (D165); None otherwise and
    # for reports written before.
    fallback: FallbackReason | None = None
    writer_details: WriterDetails | None = None
    # None for fixed sentences, when the model gave no answer, and for reports before D200.
    raw_draft: RawDraft | None = None
    # Every passage the writer was given, best first; empty when it needed none. None: a report
    # from before they were stored (D211).
    passages: Annotated[list[RetrievedPassage], Field(max_length=MAX_PASSAGES)] | None = None

    @model_validator(mode="after")
    def _one_check_per_sentence(self) -> Self:
        if len(self.checks.findings) != len(self.report.findings) or len(
            self.checks.impression
        ) != len(self.report.impression):
            raise ValueError("every sentence needs exactly one check")
        pairs = [
            *zip(self.report.findings, self.checks.findings, strict=True),
            *zip(self.report.impression, self.checks.impression, strict=True),
        ]
        for sentence, check in pairs:
            if any(claim.end > len(sentence) for claim in check.claims):
                raise ValueError("a claim's span lies outside its sentence")
        if self.fallback is not None and self.test_fault:
            raise ValueError("a fallback report never has the deliberate mistake")
        return self
