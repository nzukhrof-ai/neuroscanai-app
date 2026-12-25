"""Dates in the reader's time zone, always labelled (D190)."""

from datetime import UTC, datetime

import pytest

from app.core.local_time import moment_text, zone_of

MOMENT = datetime(2026, 7, 1, 9, 5, tzinfo=UTC)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Asia/Karachi", "1 July 2026, 14:05 (UTC+05:00)"),
        ("Europe/Paris", "1 July 2026, 11:05 (UTC+02:00)"),  # summer time
        ("America/Argentina/Buenos_Aires", "1 July 2026, 06:05 (UTC-03:00)"),
        ("Asia/Kathmandu", "1 July 2026, 14:50 (UTC+05:45)"),
    ],
)
def test_a_known_zone(name: str, text: str) -> None:
    assert moment_text(MOMENT, zone_of(name)) == text


@pytest.mark.parametrize(
    "name",
    [None, "", "Mars/Base", "America", "../../etc/passwd", "/etc/localtime", "a\0b", "A" * 65],
)
def test_anything_else_is_utc_and_says_so(name: str | None) -> None:
    assert zone_of(name) is UTC
    assert moment_text(MOMENT, zone_of(name)) == "1 July 2026, 09:05 (UTC)"
