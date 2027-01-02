"""Quiz days. A quiz day runs from 4 in the morning to 4 in the morning (DAY_STARTS_AT), so a quiz that goes
on after midnight still counts for the evening it began.

Times are timezone-aware UTC. The time zone of a quiz day is that of the computer the app runs on; in Docker,
what TZ says.
"""

from datetime import UTC, date, datetime, time, timedelta

DAY_STARTS_AT = time(hour=4)


def utc_now() -> datetime:
    return datetime.now(UTC)


def quiz_day_of(moment: datetime) -> date:
    """The quiz day at the given moment. Before 4 in the morning that is still the day before."""
    local_moment = as_utc(moment).astimezone()
    if local_moment.time() < DAY_STARTS_AT:
        return local_moment.date() - timedelta(days=1)
    return local_moment.date()


def quiz_day_bounds_in_utc(quiz_day: date) -> tuple[datetime, datetime]:
    """Start and end of a quiz day, as UTC times.

    Converted to UTC because SQLite stores times without their offset, and we store everything in UTC.
    """
    # astimezone() on a naive datetime treats it as local time in this computer's time zone.
    local_start = datetime.combine(quiz_day, DAY_STARTS_AT).astimezone()
    local_end = datetime.combine(quiz_day + timedelta(days=1), DAY_STARTS_AT).astimezone()
    return local_start.astimezone(UTC), local_end.astimezone(UTC)


def noon_of_quiz_day(quiz_day: date) -> datetime:
    """12:00 on this computer's clock, as a UTC time. It is well inside the quiz day, also on a day of 23 or
    25 hours.
    """
    return datetime.combine(quiz_day, time(hour=12)).astimezone().astimezone(UTC)


def as_utc(moment: datetime) -> datetime:
    """A naive time (as SQLite returns them) is taken to be UTC."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)
