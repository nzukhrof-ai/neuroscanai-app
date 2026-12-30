"""Who the patient is, as the clinician typed it (D207, D210). Every field is optional.

Kept apart from everything the AI works with: only the report header, its PDF, the History list, the
dashboard and the owner's export ever get these values. Never put them in a log, an audit entry or
an error text.
"""

import unicodedata
from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

from app.core.time import utcnow
from app.reports.printable import can_print

LETTERS = "Use Latin, Greek or Cyrillic letters: the PDF cannot print others yet."
# What a refused field says. Fixed texts, so an error never repeats what was typed.
FIELD_ERRORS = {
    "name": f"Use at most 120 characters. {LETTERS}",
    "patient_id": f"Use at most 64 characters. {LETTERS}",
    "age": "Enter whole years from 0 to 130.",
    "sex": "Choose female, male or other.",
    "referring_doctor": f"Use at most 120 characters. {LETTERS}",
    "indication": f"Use at most 500 characters. {LETTERS}",
    "exam_date": "Enter a date from 1980 up to today.",
}
NOT_VALID = "These patient details are not valid."


def _tidy(value: object) -> object:
    """One line without outer spaces; an empty box is the same as no value. Composed letters (NFC),
    because the PDF's font has "é" but not "e" with a loose accent."""
    if not isinstance(value, str):
        return value
    return " ".join(unicodedata.normalize("NFC", value).split()) or None


def _plain(value: str | None) -> str | None:
    if value is not None and not (value.isprintable() and can_print(value)):
        raise ValueError("characters that cannot be printed")
    return value


def _possible_exam_date(value: date | None) -> date | None:
    # There was no clinical MRI before about 1980.
    # One day of room at the end: it can be tomorrow already where the user is.
    if value is not None and not date(1980, 1, 1) <= value <= utcnow().date() + timedelta(days=1):
        raise ValueError("not a possible date")
    return value


# The limits are inside the "or None": applied to an empty field they would crash, and pydantic's
# message for that would hold the value.
_Line64 = Annotated[
    Annotated[str, Field(max_length=64)] | None, BeforeValidator(_tidy), AfterValidator(_plain)
]
_Line120 = Annotated[
    Annotated[str, Field(max_length=120)] | None, BeforeValidator(_tidy), AfterValidator(_plain)
]
_Line500 = Annotated[
    Annotated[str, Field(max_length=500)] | None, BeforeValidator(_tidy), AfterValidator(_plain)
]
_Years = Annotated[int, Field(strict=True, ge=0, le=130)]


class PatientDetails(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: _Line120 = None
    patient_id: _Line64 = None
    age: _Years | None = None  # never a date of birth
    sex: Literal["female", "male", "other"] | None = None
    referring_doctor: _Line120 = None
    indication: _Line500 = None
    exam_date: Annotated[date | None, AfterValidator(_possible_exam_date)] = None

    def filled(self) -> list[str]:
        """The names of the fields that hold something, for the audit log."""
        return [name for name in type(self).model_fields if getattr(self, name) is not None]

    def identifies_patient(self) -> bool:
        """Name and patient ID, which an approved report must carry (D224)."""
        return self.name is not None and self.patient_id is not None

    def changed_from(self, other: "PatientDetails") -> list[str]:
        return [
            name for name in type(self).model_fields if getattr(self, name) != getattr(other, name)
        ]
