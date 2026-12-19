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

    def after(day: date) -> Optional[date]:
        # The next date the rules allow after `day`. A calendar-only rule
        # ("every Monday") matches the day itself again, so skip that.
        return next((d for d in rules.find(day) if d > day), None)

    dates = []
    occurrence = after(start)
    while occurrence is not None and occurrence <= end:
        dates.append(occurrence)
        occurrence = after(occurrence)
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
