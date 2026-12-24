"""A moment in the reader's own time zone (D190). The browser sends its zone by name
("Asia/Karachi"); a missing or unknown one gives UTC. The text always says which it is, because a
PDF is read elsewhere and later."""

import re
from datetime import UTC, datetime, tzinfo
from zoneinfo import ZoneInfo

MAX_ZONE_NAME = 64
_NAME = re.compile(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+){0,2}")


def zone_of(name: str | None) -> tzinfo:
    """Never raises: a time zone is no reason to refuse a report."""
    if not name or len(name) > MAX_ZONE_NAME or not _NAME.fullmatch(name):
        return UTC
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):  # unknown, malformed, or a folder of zones
        return UTC


def moment_text(moment: datetime, zone: tzinfo = UTC) -> str:
    """ "25 December 2026, 14:05 (UTC+05:00)", or "... (UTC)"."""
    local = moment.astimezone(zone)
    offset = local.strftime("%z")  # "+0500"
    shown = "UTC" if zone is UTC else f"UTC{offset[:3]}:{offset[3:5]}"
    return f"{local.day} {local:%B %Y, %H:%M} ({shown})"
