"""A place in a list that is sorted newest first by time and id, for "Show more". Not a page number:
rows that are added or deleted meanwhile neither repeat nor skip another one (D120)."""

import re
import uuid
from datetime import UTC, datetime, timedelta

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_CURSOR = re.compile(r"([0-9]{1,17})_([0-9a-f]{32})")


class BadCursorError(ValueError):
    """`after` is not a value this API handed out."""


def encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    """Not the id alone: the row may be deleted before the next page is asked for."""
    return f"{(created_at - _EPOCH) // timedelta(microseconds=1)}_{row_id.hex}"


def decode_cursor(value: str) -> tuple[datetime, uuid.UUID]:
    match = _CURSOR.fullmatch(value)
    if match is None:
        raise BadCursorError
    try:
        return _EPOCH + timedelta(microseconds=int(match[1])), uuid.UUID(match[2])
    except OverflowError as exc:
        raise BadCursorError from exc
