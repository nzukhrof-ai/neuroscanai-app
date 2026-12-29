"""Requests and replies for editing and approving a report (D212, D213). An error text never repeats
what was typed."""

import unicodedata
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

from app.reports.contract import MAX_FINDINGS, MAX_SENTENCE, Sentence
from app.reports.printable import can_print
from app.reports.review import Section
from app.schemas.patient_details import LETTERS

FIELD_ERRORS = {
    "text": f"Write one sentence of at most {MAX_SENTENCE} characters. {LETTERS}",
    "name": f"Enter your name, at most 120 characters. {LETTERS}",
}
NOT_VALID = "This change is not valid."


def _tidy(value: object) -> object:
    """One line without outer spaces. An empty text stays empty and is refused: only null removes
    a sentence."""
    if not isinstance(value, str):
        return value
    return " ".join(unicodedata.normalize("NFC", value).split())


def _printable(value: str) -> str:
    if not (value.isprintable() and can_print(value)):
        raise ValueError("characters that cannot be printed")
    return value


Version = Annotated[str, Field(max_length=64)]


class EditIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    section: Section
    index: Annotated[int, Field(strict=True, ge=0, lt=MAX_FINDINGS)]
    # Null removes the sentence.
    text: Annotated[Sentence, BeforeValidator(_tidy), AfterValidator(_printable)] | None
    version: Version
    confirm: Annotated[bool, Field(strict=True)] = False  # "save anyway", after a warning


class EditSavedOut(BaseModel):
    """`saved` false: nothing was stored, because the warnings were not confirmed yet."""

    saved: bool
    warnings: list[str]


class ApprovalOut(BaseModel):
    """`approved` false: an edit contradicts the analysis on the tumor, and the clinician has not
    confirmed the warnings yet (D247). The page asks "Approve anyway?" after them."""

    approved: bool
    warnings: list[str]


class GoBackIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Version


class ApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Annotated[
        str,
        BeforeValidator(_tidy),
        Field(min_length=1, max_length=120),
        AfterValidator(_printable),
    ]
    version: Version
    confirm: Annotated[bool, Field(strict=True)] = False  # "approve anyway", after a warning
