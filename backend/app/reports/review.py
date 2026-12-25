"""A report as the clinician left it: the stored AI text with the edits laid over it (D212, D213).

The stored report file is never changed. Each edit is its own encrypted row with the old and the
new sentence; the current text is made from both every time it is shown.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.reports.contract import MAX_SENTENCE, SentenceCheck, SentenceStatus, StoredReport

Section = Literal["findings", "impression"]
SECTIONS: tuple[Section, Section] = ("findings", "impression")

NOT_REVIEWED = "AI draft, not yet reviewed"


class EditText(BaseModel):
    """The encrypted part of an edit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    old: Annotated[str, Field(max_length=MAX_SENTENCE)] | None  # None: it had been removed
    new: Annotated[str, Field(max_length=MAX_SENTENCE)] | None  # None: removed
    check: SentenceCheck | None  # of the new sentence; None when removed
    warnings: list[str] = []  # what the clinician was told and confirmed


@dataclass(frozen=True)
class Edit:
    number: int  # 1, 2, 3 ... within the report
    at: datetime
    section: Section
    index: int  # the sentence's place in the stored report
    text: EditText
    status_before: SentenceStatus | None
    status_after: SentenceStatus | None


@dataclass(frozen=True)
class Approval:
    name: str
    at: datetime


@dataclass(frozen=True)
class Review:
    version: str = "0.0"  # of what is on the screen: the edits and the patient details
    can_review: bool = False
    edits: tuple[Edit, ...] = ()
    approval: Approval | None = None
    suggested_name: str | None = None
    editor: str | None = None  # the account; only the owner of a scan can edit


NO_REVIEW = Review()


@dataclass(frozen=True)
class CurrentSentence:
    section: Section
    index: int
    original: str
    text: str | None  # None: removed
    check: SentenceCheck | None  # None: removed
    edits: tuple[Edit, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.edits) and self.text != self.original


def current_sentences(content: StoredReport, edits: tuple[Edit, ...] = ()) -> list[CurrentSentence]:
    """Every sentence of the stored report in its order, as it reads now."""
    out: list[CurrentSentence] = []
    for section in SECTIONS:
        texts: list[str] = getattr(content.report, section)
        checks: list[SentenceCheck] = getattr(content.checks, section)
        for index, (original, check) in enumerate(zip(texts, checks, strict=True)):
            mine = tuple(e for e in edits if (e.section, e.index) == (section, index))
            last = mine[-1].text if mine else None
            out.append(
                CurrentSentence(
                    section=section,
                    index=index,
                    original=original,
                    text=last.new if last else original,
                    check=last.check if last else check,
                    edits=mine,
                )
            )
    return out
