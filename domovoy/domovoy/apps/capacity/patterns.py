"""Where a part's occurrences fall."""

from datetime import date, datetime, timedelta
from typing import Optional

from dateutil.rrule import DAILY, WEEKLY, rrule

from domovoy.apps.capacity.shapes import MAX_OCCURRENCES, MAX_PATTERN_DAYS, Repeat, RepeatUnit


class PatternError(ValueError):
    pass


def nominal_dates(start: date, repeat: Optional[Repeat]) -> list[date]:
    """The start of each occurrence, where the pattern puts it. Raises
    PatternError for a pattern that never happens or runs too long."""
    if repeat is None:
        return [start]
    if repeat.until is not None and repeat.until < start:
        raise PatternError("The pattern ends before it starts")
    rule = rrule(
        DAILY if repeat.unit == RepeatUnit.DAY else WEEKLY,
        interval=repeat.every,
        dtstart=datetime.combine(start, datetime.min.time()),
        until=datetime.combine(repeat.until, datetime.min.time()) if repeat.until else None,
        count=repeat.count,
    )
    last_allowed = start + timedelta(days=MAX_PATTERN_DAYS)
    dates = []
    for when in rule:
        if len(dates) == MAX_OCCURRENCES or when.date() > last_allowed:
            raise PatternError(
                f"A pattern can have up to {MAX_OCCURRENCES} occurrences over two years"
            )
        dates.append(when.date())
    return dates
