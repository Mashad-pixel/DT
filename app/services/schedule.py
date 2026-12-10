"""Date and time helpers for needed-by times and recurring sessions.

India does not observe daylight saving time, so a fixed +05:30 offset is exact. Session
times are entered in India Standard Time (IST) and stored as UTC.
"""

from datetime import date, datetime, timezone

from app.timeutil import IST, to_utc


def ist_date(value: datetime) -> date:
    """Return the calendar date of a moment in India Standard Time."""
    return to_utc(value).astimezone(IST).date()


def reference_date_for(required_at: datetime | None, today: date) -> date:
    """Date on which donor eligibility is judged for a request.

    A donor must be eligible on the day the blood is needed, not only today. If the need is
    later than today, eligibility is checked on that later day. Past or missing needed-by times
    fall back to today.
    """
    if required_at is None:
        return today
    return max(today, ist_date(required_at))


def combine_ist(day: date, hhmm: str) -> datetime:
    """Build an aware datetime for `day` at local time `hhmm` in India, returned in UTC."""
    hour, minute = (int(part) for part in hhmm.split(":"))
    local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)
    return local.astimezone(timezone.utc)
