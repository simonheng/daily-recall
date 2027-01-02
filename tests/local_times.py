"""Times on this computer's clock, for tests of quiz days."""

from datetime import UTC, datetime


def local_time(day: int, hour: int, minute: int = 0) -> datetime:
    """A time on this computer's clock, in December 2026."""
    return datetime(2026, 12, day, hour, minute).astimezone(UTC)
