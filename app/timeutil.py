"""Time helpers with no dependency on the rest of the app.

Kept separate so that schemas and services can both import them without a circular import.
India does not observe daylight saving time, so a fixed +05:30 offset is exact.
"""

from datetime import date, datetime, timedelta, timezone

IST: timezone = timezone(timedelta(hours=5, minutes=30))


def to_utc(value: datetime) -> datetime:
    """Return an aware UTC datetime. Naive values are treated as UTC (SQLite returns naive values)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


MAX_NEEDED_BY_DAYS: int = 365


def check_needed_by(value: datetime | None) -> datetime | None:
    """Reject needed-by times that are already past or more than a year away."""
    if value is None:
        return None
    moment = to_utc(value)
    now = datetime.now(timezone.utc)
    if moment <= now:
        raise ValueError("The needed-by time must be in the future.")
    if moment > now + timedelta(days=MAX_NEEDED_BY_DAYS):
        raise ValueError("The needed-by time must be within the next year.")
    return value


def check_plan_start(value: date) -> date:
    """The first session of a recurring plan cannot be on a day that has already passed (India time)."""
    if value < datetime.now(IST).date():
        raise ValueError("The first session date cannot be in the past.")
    return value

