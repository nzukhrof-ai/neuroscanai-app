"""Time helpers. Every timestamp in NeuroScanAI is timezone-aware and in UTC."""

from datetime import UTC, datetime


def utcnow() -> datetime:
    """The current time as an aware datetime in UTC. Never use datetime.now() without a zone."""
    return datetime.now(UTC)
