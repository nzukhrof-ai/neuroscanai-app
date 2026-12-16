"""The report format, shared with the RAG work package (docs/api.md, D106).

    {"findings": [sentences], "impression": [sentences], "sources": [chunk ids], "model": "<name>"}

One sentence per item, because each item gets one status: two sentences in one item could hide a
contradicted one behind a verified one. A writer's output is untrusted text (an LLM in Phase 3),
so it is checked here before anything is stored, and it is always shown as plain text.

The statuses are kept beside the report, never inside it, so the writer's format stays as agreed.
"""

import re
from enum import StrEnum
from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

_STRICT = ConfigDict(strict=True, extra="forbid", frozen=True)

MAX_SENTENCE = 500
MAX_FINDINGS = 30
MAX_IMPRESSION = 10
MAX_SOURCES = 50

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


class Report(BaseModel):
    """What a writer returns. Exactly these four keys."""

    model_config = _STRICT

    findings: Annotated[list[Sentence], Field(min_length=1, max_length=MAX_FINDINGS)]
    impression: Annotated[list[Sentence], Field(min_length=1, max_length=MAX_IMPRESSION)]
    sources: Annotated[list[ChunkId], Field(max_length=MAX_SOURCES)]
    model: ModelName

    def sentences(self) -> list[str]:
        return [*self.findings, *self.impression]


class SentenceStatus(StrEnum):
    """About the location claims in a sentence: side, region and volume, nothing else. With several
    claims the worst status wins: contradicted, then cannot verify, then verified (D115)."""

    VERIFIED = "verified"  # "Location verified": matches the tumor outline
    CONTRADICTED = "contradicted"  # "Location contradicted"
    CANNOT_VERIFY = "cannot_verify"  # there is a claim, but nothing to compare it with
    NO_LOCATION_CLAIM = "no_location_claim"  # no side, region or volume; shown as a dash


class SentenceCheck(BaseModel):
    model_config = _STRICT

    status: SentenceStatus
    evidence: Annotated[str, Field(min_length=1, max_length=MAX_SENTENCE)]


class Checks(BaseModel):
    """One check per sentence, in the order of the report."""

    model_config = _STRICT

    findings: list[SentenceCheck]
    impression: list[SentenceCheck]


class StoredReport(BaseModel):
    """The content of the encrypted report file."""

    model_config = _STRICT

    report: Report
    checks: Checks
    checker: ModelName
    # The mock writer named a wrong side on purpose. Never a real error (D109).
    test_fault: bool

    @model_validator(mode="after")
    def _one_check_per_sentence(self) -> Self:
        if len(self.checks.findings) != len(self.report.findings) or len(
            self.checks.impression
        ) != len(self.report.impression):
            raise ValueError("every sentence needs exactly one check")
        return self
