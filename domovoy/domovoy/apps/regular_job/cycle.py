"""A job's cycle: the usual gap between its scheduled dates while it's in
season. Overdue jobs are ranked by how many cycles late they are, so a
weekly job a week overdue counts the same as a yearly job a year overdue.

The cycle comes from the rules, not from when the job was actually done: a
neglected job's history would stretch its cycle and so hide the neglect.
"""

from datetime import date, timedelta
from statistics import median
from typing import Optional

from django.utils import timezone

from domovoy.apps.regular_job.rules import Ruleset

def next_scheduled(rules: Ruleset, day: date) -> Optional[date]:
    """The first date after `day` that the rules allow. (A calendar-only
    rule, "every Monday", matches the day itself again, so that's skipped.)"""
    return next((d for d in rules.find(day) if d > day), None)


# Four years: enough gaps for a yearly job, and to see a seasonal job's breaks.
SIMULATED_DAYS = 4 * 364
# A gap this many times the median or more is a break between seasons (a
# weekly job that stops for the winter), not part of the cycle. Gaps inside a
# week's pattern (Mon-Fri, or Sat and Sun) are well within it.
OFF_SEASON = 8


def scheduled_dates(rules: Ruleset, start: Optional[date] = None, days: int = SIMULATED_DAYS) -> list[date]:
    """The dates the rules schedule within `days` of `start` (default today),
    if each occurrence is done on its due date (as the next one is then
    counted from it)."""
    if not rules.rules:
        return []
    start = start or timezone.now().date()
    end = start + timedelta(days=days)

    dates = []
    occurrence = next_scheduled(rules, start)
    while occurrence is not None and occurrence <= end:
        dates.append(occurrence)
        occurrence = next_scheduled(rules, occurrence)
    return dates


def cycle_days(rules: Ruleset, start: Optional[date] = None) -> Optional[float]:
    """The average gap in days between scheduled dates, leaving out breaks
    between seasons. None without at least two dates to go on."""
    dates = scheduled_dates(rules, start)
    gaps = [(later - earlier).days for earlier, later in zip(dates, dates[1:])]
    if not gaps:
        return None
    usual = median(gaps)
    in_season = [gap for gap in gaps if gap < OFF_SEASON * usual]
    return sum(in_season) / len(in_season)


# How far back pace looks: a year (or four of the job's cycles, if longer), so
# every season of a seasonal job counts.
PACE_DAYS = 365


def pace(rules: Ruleset, done: list[date], since: date, until: date) -> Optional[dict]:
    """How often a job was done after `since` up to `until`, against how often
    its rules intended. `done`: the days it was done. (For a job first done
    within the period, pass that day as `since`: the count starts from it.)

    The intended count simulates the rules over the period, each time done on
    its due date, so a seasonal job is only expected in season. `ratio` is
    intended / done: 1 on schedule, 2 when it's done half as often as
    intended (its gaps typically twice as long), 0.5 twice as often; null if
    it wasn't done at all. None without rules or anything to go on."""
    if not rules.rules or since >= until:
        return None
    intended = len(scheduled_dates(rules, since, (until - since).days))
    times = sum(1 for day in done if since < day <= until)
    if not intended and not times:
        return None
    return {
        "since": since,
        "intended": intended,
        "done": times,
        "ratio": intended / times if times else None,
    }
