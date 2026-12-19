"""Hours of work by tag and phase, per week, month, quarter or year
(docs/CAPACITY.md, "Interface": totals).

Hours are the load times the length of its slot, from the person's own slot
times, so they keep their meaning once precise times exist. Tags with the same
name, whatever the case, are one tag across the person's homes. A commitment
with several tags counts under each, so tag rows can add up to more than the
total; untagged work has a row of its own."""

from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum
from typing import Optional

from domovoy.apps.capacity.load import expand, sources_of
from domovoy.apps.capacity.models import Commitment, CommitmentStatus, PhaseName, Tag
from domovoy.apps.dmv_home.models import Membership
from domovoy.apps.dmv_user.day_slots import SLOTS, SlotTimes

PHASE_ORDER = [PhaseName.PREPARATION, PhaseName.MAIN, PhaseName.WRAP_UP]


class Group(str, Enum):
    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"


def period_start(day: date, group: Group) -> date:
    if group == Group.WEEK:
        return day - timedelta(days=day.weekday())
    if group == Group.MONTH:
        return day.replace(day=1)
    if group == Group.QUARTER:
        return date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
    return date(day.year, 1, 1)


def next_period(start: date, group: Group) -> date:
    if group == Group.WEEK:
        return start + timedelta(days=7)
    if group == Group.YEAR:
        return date(start.year + 1, 1, 1)
    months = 1 if group == Group.MONTH else 3
    month = start.month - 1 + months
    return date(start.year + month // 12, month % 12 + 1, 1)


def periods(start: date, end: date, group: Group) -> list[date]:
    """The starts of the whole periods covering start to end."""
    starts = [period_start(start, group)]
    while (following := next_period(starts[-1], group)) <= end:
        starts.append(following)
    return starts


@dataclass
class Row:
    tag: Optional[str]  # None for untagged work
    phase: PhaseName
    confirmed: list[float]
    tentative: list[float]


@dataclass
class Totals:
    start: date  # widened to whole periods
    end: date
    group: Group
    periods: list[date]
    rows: list[Row] = field(default_factory=list)
    # Each commitment once, however many tags it has.
    confirmed: list[float] = field(default_factory=list)
    tentative: list[float] = field(default_factory=list)


def totals_for(
    user, start: date, end: date, group: Group, tag: Optional[str] = None
) -> Totals:
    """The person's hours over whole periods covering start to end, across all
    their homes. With `tag`, only work with that tag."""
    starts = periods(start, end, group)
    start, end = starts[0], next_period(starts[-1], group) - timedelta(days=1)
    column = {period: i for i, period in enumerate(starts)}
    width = len(starts)

    home_ids = Membership.objects.filter(user=user).values_list("home_id", flat=True)
    commitments = Commitment.objects.filter(home_id__in=home_ids)
    if tag:
        commitments = commitments.filter(
            id__in=Commitment.objects.filter(tags__name__iexact=tag).values("id")
        )
    commitments = commitments.prefetch_related("parts__occurrences", "tags").order_by("id")
    slot_times = SlotTimes.model_validate(user.slot_times)
    slot_hours = [slot_times.hours(slot) for slot in SLOTS]

    totals = Totals(start, end, group, starts, confirmed=[0.0] * width, tentative=[0.0] * width)
    rows: dict[tuple[Optional[str], PhaseName], Row] = {}
    names: dict[str, str] = {}
    for placed in expand(sources_of(commitments), start, end):
        load = [placed.span.shape.load.get(slot) for slot in SLOTS]
        hours = sum(share * length for share, length in zip(load, slot_hours)) / 100
        if not hours:
            continue
        tentative = placed.commitment.status == CommitmentStatus.TENTATIVE
        tags = {t.name.lower(): t.name for t in placed.commitment.tags.all()} or {None: None}
        for key, name in tags.items():
            if key is not None:
                names[key] = min(names.get(key, name), name)  # one spelling, whichever home
        phase = PhaseName(placed.span.phase)
        for day in placed.span.days(start, end):
            i = column[period_start(day, group)]
            (totals.tentative if tentative else totals.confirmed)[i] += hours
            for key in tags:
                row = rows.get((key, phase))
                if row is None:
                    row = rows[(key, phase)] = Row(key, phase, [0.0] * width, [0.0] * width)
                (row.tentative if tentative else row.confirmed)[i] += hours

    def order(row: Row):
        return (row.tag is None, row.tag or "", PHASE_ORDER.index(row.phase))

    for row in sorted(rows.values(), key=order):
        row.tag = names[row.tag] if row.tag is not None else None
        totals.rows.append(row)
    totals.confirmed = [round(h, 1) for h in totals.confirmed]
    totals.tentative = [round(h, 1) for h in totals.tentative]
    for row in totals.rows:
        row.confirmed = [round(h, 1) for h in row.confirmed]
        row.tentative = [round(h, 1) for h in row.tentative]
    return totals


def tags_of(user) -> list[str]:
    """The tags in the person's homes, one spelling each, by name."""
    names: dict[str, str] = {}
    home_ids = Membership.objects.filter(user=user).values_list("home_id", flat=True)
    for name in Tag.objects.filter(home_id__in=home_ids).values_list("name", flat=True):
        names[name.lower()] = min(names.get(name.lower(), name), name)
    return [names[key] for key in sorted(names)]
