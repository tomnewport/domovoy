"""How busy each person is, per day and slot, across all their homes
(docs/CAPACITY.md, "Calculating load"). What the viewer may see of it is
decided by `access.Viewer`."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from domovoy.apps.capacity.access import Person, Viewer
from domovoy.apps.capacity.models import Commitment, CommitmentStatus, Occurrence, PartShape, Span
from domovoy.apps.dmv_home.models import Membership
from domovoy.apps.dmv_user.day_slots import SLOTS, NormalCapacity

# The most days one request covers.
MAX_RANGE_DAYS = 3 * 366


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def whole_weeks(start: date, end: date) -> tuple[date, date]:
    """The range widened to whole weeks, Monday to Sunday."""
    return monday_of(start), monday_of(end) + timedelta(days=6)


@dataclass
class DayLoad:
    """Load per slot (morning, afternoon, evening), in % of a slot. Sums of
    several commitments, so it can pass 100."""

    confirmed: list[int] = field(default_factory=lambda: [0, 0, 0])
    tentative: list[int] = field(default_factory=lambda: [0, 0, 0])

    def add(self, other: "DayLoad"):
        for i in range(3):
            self.confirmed[i] += other.confirmed[i]
            self.tentative[i] += other.tentative[i]


@dataclass
class Source:
    """A commitment's parts, each with its shape and occurrences. A draft's
    are unsaved, so previews and saved commitments expand the same way."""

    commitment: Commitment
    parts: list[tuple[int, PartShape, list[Occurrence]]]  # (part id, shape, occurrences)


def sources_of(commitments) -> list[Source]:
    """Expects parts and their occurrences prefetched."""
    return [
        Source(c, [(p.id, p.shape(), list(p.occurrences.all())) for p in c.parts.all()])
        for c in commitments
    ]


@dataclass
class Placed:
    """One phase of one occurrence, inside the range."""

    commitment: Commitment
    part_id: int
    occurrence: Occurrence
    span: Span


def expand(sources: list[Source], start: date, end: date) -> list[Placed]:
    """Every phase of every occurrence that falls in the range."""
    placed = []
    for source in sources:
        for part_id, shape, occurrences in source.parts:
            for occurrence in occurrences:
                for span in occurrence.spans(shape):
                    if span.first <= end and span.last >= start:
                        placed.append(Placed(source.commitment, part_id, occurrence, span))
    return placed


def home_days(placed: list[Placed], start: date, end: date) -> dict[int, dict[date, DayLoad]]:
    """Load per home and day. Every member of a home carries all of it."""
    homes = defaultdict(lambda: defaultdict(DayLoad))
    for p in placed:
        tentative = p.commitment.status == CommitmentStatus.TENTATIVE
        load = [p.span.shape.load.get(slot) for slot in SLOTS]
        for day in p.span.days(start, end):
            target = homes[p.commitment.home_id][day]
            bucket = target.tentative if tentative else target.confirmed
            for i in range(3):
                bucket[i] += load[i]
    return homes


def percent(load: int, normal: int) -> Optional[int]:
    """Utilisation; None where nothing is normally available."""
    return round(100 * load / normal) if normal else None


@dataclass
class WeekLoad:
    start: date  # Monday
    # Load over the week's normal capacity, in %: confirmed work only, and
    # with tentative work added. None for a week with no normal capacity.
    confirmed: Optional[int]
    with_tentative: Optional[int]
    # The day with the highest utilisation (with tentative work), as a
    # single overloaded day disappears in a weekly figure. None for a week
    # without load in normal hours.
    busiest_day: Optional[date]
    busiest_day_confirmed: Optional[int]
    busiest_day_with_tentative: Optional[int]
    # Load in a slot with no normal capacity: always worth a look.
    out_of_hours: bool
    # Within capacity on confirmed work, over it with tentative work.
    at_risk: bool


def weeks(days: dict[date, DayLoad], normal: NormalCapacity, start: date, end: date) -> list[WeekLoad]:
    """Weekly figures for a range of whole weeks."""
    result = []
    monday = start
    while monday <= end:
        week_confirmed = week_tentative = week_normal = 0
        out_of_hours = False
        busiest = None  # (utilisation, day, confirmed %)
        for offset in range(7):
            day = monday + timedelta(days=offset)
            capacity = normal.on(day)
            load = days.get(day, DayLoad())
            day_normal = sum(capacity.get(slot) for slot in SLOTS)
            day_confirmed = sum(load.confirmed)
            day_total = day_confirmed + sum(load.tentative)
            week_normal += day_normal
            week_confirmed += day_confirmed
            week_tentative += sum(load.tentative)
            for i, slot in enumerate(SLOTS):
                if capacity.get(slot) == 0 and load.confirmed[i] + load.tentative[i] > 0:
                    out_of_hours = True
            if day_normal and day_total:
                utilisation = percent(day_total, day_normal)
                if busiest is None or utilisation > busiest[0]:
                    busiest = (utilisation, day, percent(day_confirmed, day_normal))
        confirmed = percent(week_confirmed, week_normal)
        with_tentative = percent(week_confirmed + week_tentative, week_normal)
        result.append(
            WeekLoad(
                start=monday,
                confirmed=confirmed,
                with_tentative=with_tentative,
                busiest_day=busiest[1] if busiest else None,
                busiest_day_confirmed=busiest[2] if busiest else None,
                busiest_day_with_tentative=busiest[0] if busiest else None,
                out_of_hours=out_of_hours,
                at_risk=confirmed is not None and confirmed <= 100 < with_tentative,
            )
        )
        monday += timedelta(days=7)
    return result


@dataclass
class PersonLoad:
    person: Person
    normal: NormalCapacity
    days: dict[date, DayLoad]
    weeks: list[WeekLoad]
    # The commitments in the range the viewer may see in full.
    commitment_ids: list[int]


@dataclass
class LoadReport:
    start: date
    end: date
    people: list[PersonLoad]
    # What the viewer may see in full, of the commitments in the range.
    commitments: list[Commitment]
    placed: list[Placed]


def load_for(
    viewer: Viewer,
    people: list[Person],
    start: date,
    end: date,
    draft: Optional[Source] = None,
    tag: Optional[str] = None,
) -> LoadReport:
    """The people's load over whole weeks covering start to end, with the
    detail the viewer may see. Totals always count every home.

    With a draft, the load as it would be: the draft stands in for the
    stored commitment with its id (if any), or is added. With a tag, only
    the commitments with that tag (whatever the case) count."""
    start, end = whole_weeks(start, end)
    user_ids = [p.user.id for p in people]
    homes_of = defaultdict(set)
    for user_id, home_id in Membership.objects.filter(user_id__in=user_ids).values_list(
        "user_id", "home_id"
    ):
        homes_of[user_id].add(home_id)
    all_home_ids = set().union(*homes_of.values()) if homes_of else set()

    commitments = (
        Commitment.objects.filter(home_id__in=all_home_ids)
        .select_related("home")
        .prefetch_related("parts__occurrences", "tags")
        .order_by("id")
    )
    if tag:
        commitments = commitments.filter(
            id__in=Commitment.objects.filter(tags__name__iexact=tag).values("id")
        )
    if draft is not None and draft.commitment.id is not None:
        commitments = commitments.exclude(id=draft.commitment.id)
    sources = sources_of(commitments)
    if draft is not None:
        sources.append(draft)
    placed = expand(sources, start, end)
    by_home = home_days(placed, start, end)

    visible = [p for p in placed if viewer.can_see(p.commitment)]
    in_range = {p.commitment.id: p.commitment for p in visible}

    report = []
    for person in people:
        days = defaultdict(DayLoad)
        for home_id in homes_of[person.user.id]:
            for day, load in by_home.get(home_id, {}).items():
                days[day].add(load)
        normal = NormalCapacity.model_validate(person.user.normal_capacity)
        report.append(
            PersonLoad(
                person=person,
                normal=normal,
                days=dict(sorted(days.items())),
                weeks=weeks(days, normal, start, end),
                commitment_ids=sorted(
                    c.id
                    for c in in_range.values()
                    if c.id is not None and c.home_id in homes_of[person.user.id]
                ),
            )
        )
    return LoadReport(
        start=start,
        end=end,
        people=report,
        commitments=[c for c in in_range.values() if c.id is not None],
        placed=visible,
    )
