"""Clock formatting for the wall sign. Always America/New_York."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def now_ny() -> datetime:
    return datetime.now(NY)


def format_clock(dt: datetime) -> str:
    """Format a time as '8:05 AM' in New York."""
    local = dt.astimezone(NY)
    return local.strftime("%I:%M %p").lstrip("0")


def format_time_of_day(value: time) -> str:
    """Format a clock time as '9:00 AM'."""
    sample = datetime(2000, 1, 1, value.hour, value.minute, value.second, tzinfo=NY)
    return format_clock(sample)


def in_quiet_hours(when: datetime, start: time, end: time) -> bool:
    """True when New York wall time is inside [start, end).

    The start minute is quiet and the end minute is not, so 08:59 is quiet
    and 09:00 is not when the window ends at 09:00. Equal endpoints mean
    there is no quiet window. A start later than the end crosses midnight.
    """
    if start == end:
        return False
    if when.tzinfo is None:
        local = when.replace(tzinfo=NY)
    else:
        local = when.astimezone(NY)
    current = local.time()
    if start < end:
        return start <= current < end
    return current >= start or current < end


def format_clock_rounded(dt: datetime) -> str:
    """Nearest-minute clock, so it matches a rounded duration."""
    local = dt.astimezone(NY).replace(microsecond=0)
    if local.second >= 30:
        local += timedelta(minutes=1)
    return format_clock(local.replace(second=0))


def round_minutes(seconds: float) -> int:
    if seconds <= 0:
        return 0
    return int(seconds / 60.0 + 0.5)
