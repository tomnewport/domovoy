"""What changing a part does to its occurrences (docs/CAPACITY.md, "Editing
patterns"). Planning is pure, so previews and dry runs use it too; `apply`
writes a plan.

- Occurrences that never varied follow the pattern silently.
- A varied occurrence whose date the pattern moves needs a decision: keep
  its variation, keep its date, follow the pattern, or take a given date.
- Varied occurrences that drop off the end need a decision to remove them.
- Past occurrences don't change. If a repeating part has any, and its
  pattern or phases change, the part is split: the old part ends with its
  past occurrences, and a new part carries on with the change. Occurrences
  are moved between parts, not recreated, so what refers to them follows.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum
from typing import Optional

from domovoy.apps.capacity.milestones import split_definitions
from domovoy.apps.capacity.models import Occurrence, Part, PartShape
from domovoy.apps.capacity.patterns import nominal_dates
from domovoy.apps.capacity.shapes import Phase, Repeat, RepeatUnit


Day = date  # for fields named `date`, which would hide the type


class Choice(str, Enum):
    KEEP_VARIATION = "keep_variation"  # the same offset from the new date
    KEEP_DATE = "keep_date"  # where it is now
    FOLLOW_PATTERN = "follow_pattern"  # like the others: no offset, length or cancellation
    DATE = "date"  # a given date
    REMOVE = "remove"  # for those that drop off the end


@dataclass(frozen=True)
class Decision:
    part_id: int
    index: int  # the occurrence's index before the change
    choice: Choice
    date: Optional[Day] = None


@dataclass
class PartChange:
    """What a part is to become (from the API's PartRequest)."""

    name: str
    start_date: date
    main: Phase
    preparation: Optional[Phase] = None
    wrap_up: Optional[Phase] = None
    repeat: Optional[Repeat] = None

    def shape(self) -> PartShape:
        return PartShape(self.main, self.preparation, self.wrap_up)

    def fields(self) -> dict:
        dump = lambda value: value.model_dump(mode="json") if value is not None else None  # noqa: E731
        return {
            "name": self.name,
            "start_date": self.start_date,
            "main": dump(self.main),
            "preparation": dump(self.preparation),
            "wrap_up": dump(self.wrap_up),
            "repeat": dump(self.repeat),
        }


@dataclass
class Planned:
    """An occurrence as it will be. `source` is the stored occurrence it
    continues, if any."""

    index: int
    nominal_date: date
    offset_days: int = 0
    length_override: Optional[int] = None
    cancelled: bool = False
    source: Optional[Occurrence] = None

    @property
    def start(self) -> date:
        return self.nominal_date + timedelta(days=self.offset_days)


@dataclass
class Question:
    """A varied occurrence the change would move or remove."""

    index: int
    start: date  # where it is now
    offset_days: int
    length_override: Optional[int]
    cancelled: bool
    # Where it goes, by choice; None means removed (it dropped off the end).
    nominal_date: Optional[date]

    def outcome(self, choice: Choice, chosen: Optional[date]) -> Optional[date]:
        """The start the choice gives (None for a removal)."""
        if self.nominal_date is None:
            return None
        return {
            Choice.KEEP_VARIATION: self.nominal_date + timedelta(days=self.offset_days),
            Choice.KEEP_DATE: self.start,
            Choice.FOLLOW_PATTERN: self.nominal_date,
            Choice.DATE: chosen,
        }.get(choice)


@dataclass
class PartPlan:
    part_id: Optional[int]
    change: PartChange
    occurrences: list[Planned] = field(default_factory=list)
    # Split: the old part keeps its first `kept` occurrences, and
    # `occurrences` go to a new part. 0 means the part changes in place.
    kept: int = 0
    moved: int = 0  # occurrences that follow the pattern to a new date
    added: int = 0
    removed: int = 0
    questions: list[Question] = field(default_factory=list)
    unanswered: list[Question] = field(default_factory=list)

    @property
    def split(self) -> bool:
        return self.kept > 0


def is_varied(occurrence: Occurrence) -> bool:
    return bool(occurrence.offset_days or occurrence.length_override or occurrence.cancelled)


def interval_days(repeat: Optional[Repeat]) -> Optional[int]:
    if repeat is None:
        return None
    return repeat.every * (7 if repeat.unit == RepeatUnit.WEEK else 1)


def match_nearest(old: list[Occurrence], dates: list[date], tolerance: Optional[int]):
    """Pairs (old occurrence, new position) by nearest nominal date, each used
    once, closest first, within `tolerance` days (None: any distance)."""
    pairs = sorted(
        (abs((d - o.nominal_date).days), o.index, j)
        for o in old
        for j, d in enumerate(dates)
        if tolerance is None or abs((d - o.nominal_date).days) <= tolerance
    )
    by_index = {o.index: o for o in old}
    used_old, used_new, matched = set(), set(), {}
    for _, old_index, j in pairs:
        if old_index in used_old or j in used_new:
            continue
        used_old.add(old_index)
        used_new.add(j)
        matched[j] = by_index[old_index]
    return matched


def plan_part(
    part: Optional[Part],
    change: PartChange,
    decisions: dict[tuple[int, int], Decision],
    today: date,
) -> PartPlan:
    """What saving `change` over `part` (None for a new part) would do.

    Questions without a decision are answered with the default (keep the
    variation; remove those past the end) and listed in `unanswered`."""
    dates = nominal_dates(change.start_date, change.repeat)
    if part is None:
        return PartPlan(
            part_id=None,
            change=change,
            occurrences=[Planned(i, d) for i, d in enumerate(dates)],
            added=len(dates),
        )

    old = sorted(part.occurrences.all(), key=lambda o: o.index)
    structural = (
        change.start_date != part.start_date
        or change.repeat != part.repeat_rule()
        or change.shape() != part.shape()
    )
    past = 0
    while past < len(old) and old[past].start < today:
        past += 1
    split = structural and part.repeat is not None and past > 0

    plan = PartPlan(part_id=part.id, change=change)
    if split:
        plan.kept = past
        future = old[past:]
        if change.start_date == part.start_date:
            candidates = dates[past:]
            matched = dict(enumerate(future[: len(candidates)]))
        else:
            candidates = [d for d in dates if d >= today]
            matched = match_nearest(future, candidates, (interval_days(change.repeat) or 0) // 2)
        if candidates and candidates[0] != dates[0]:
            # The new part starts with the first occurrence it carries.
            repeat = change.repeat
            if repeat is not None and repeat.count is not None:
                repeat = repeat.model_copy(update={"count": len(candidates)})
            plan.change = PartChange(
                name=change.name,
                start_date=candidates[0],
                main=change.main,
                preparation=change.preparation,
                wrap_up=change.wrap_up,
                repeat=repeat,
            )
    else:
        future = old
        candidates = dates
        if change.start_date == part.start_date:
            matched = dict(enumerate(old[: len(dates)]))
        else:
            matched = match_nearest(old, dates, (interval_days(change.repeat) or 0) // 2)
            if change.repeat is None and part.repeat is None:
                matched = {0: old[0]} if old else {}

    for j, nominal in enumerate(candidates):
        source = matched.get(j)
        if source is None:
            plan.occurrences.append(Planned(j, nominal))
            plan.added += 1
            continue
        planned = Planned(
            j,
            nominal,
            source.offset_days,
            source.length_override,
            source.cancelled,
            source=source,
        )
        if nominal != source.nominal_date:
            if not is_varied(source):
                plan.moved += 1
            else:
                question = Question(
                    source.index,
                    source.start,
                    source.offset_days,
                    source.length_override,
                    source.cancelled,
                    nominal,
                )
                plan.questions.append(question)
                decision = decisions.get((part.id, source.index))
                if decision is None:
                    plan.unanswered.append(question)
                elif decision.choice == Choice.FOLLOW_PATTERN:
                    planned.offset_days, planned.length_override, planned.cancelled = 0, None, False
                elif decision.choice in (Choice.KEEP_DATE, Choice.DATE):
                    start = question.outcome(decision.choice, decision.date) or nominal
                    planned.offset_days = (start - nominal).days
        plan.occurrences.append(planned)

    carried = {p.source.index for p in plan.occurrences if p.source is not None}
    for occurrence in future:
        if occurrence.index in carried:
            continue
        plan.removed += 1
        if is_varied(occurrence):
            question = Question(
                occurrence.index,
                occurrence.start,
                occurrence.offset_days,
                occurrence.length_override,
                occurrence.cancelled,
                None,
            )
            plan.questions.append(question)
            if (part.id, occurrence.index) not in decisions:
                plan.unanswered.append(question)
    return plan


def apply(plan: PartPlan, part: Part):
    """Write a plan made against `part` (unsaved for a new part)."""
    if plan.split:
        kept = sorted(part.occurrences.all(), key=lambda o: o.index)[: plan.kept]
        old_repeat = part.repeat_rule()
        part.repeat = old_repeat.model_copy(
            update={"until": None, "count": plan.kept}
        ).model_dump(mode="json")
        part.save()
        if not plan.occurrences:
            part.occurrences.exclude(id__in=[o.id for o in kept]).delete()
            return part
        target = Part(commitment=part.commitment)
    else:
        kept = []
        target = part
    for name, value in plan.change.fields().items():
        setattr(target, name, value)
    target.save()
    if plan.split:
        split_definitions(part, target, kept)

    sources = {p.source.id for p in plan.occurrences if p.source is not None}
    keep_ids = sources | {o.id for o in kept}
    if part.pk:
        part.occurrences.exclude(id__in=keep_ids).delete()
    reused = [p.source for p in plan.occurrences if p.source is not None]
    # Indices are unique per part: move the reused ones out of the way first.
    for occurrence in reused:
        occurrence.index += 1_000_000
        occurrence.part = target
    Occurrence.objects.bulk_update(reused, ["index", "part"])
    new = []
    for planned in plan.occurrences:
        if planned.source is None:
            new.append(
                Occurrence(
                    part=target,
                    index=planned.index,
                    nominal_date=planned.nominal_date,
                    offset_days=planned.offset_days,
                    length_override=planned.length_override,
                    cancelled=planned.cancelled,
                )
            )
            continue
        occurrence = planned.source
        occurrence.index = planned.index
        occurrence.nominal_date = planned.nominal_date
        occurrence.offset_days = planned.offset_days
        occurrence.length_override = planned.length_override
        occurrence.cancelled = planned.cancelled
    Occurrence.objects.bulk_update(
        reused, ["index", "nominal_date", "offset_days", "length_override", "cancelled"]
    )
    Occurrence.objects.bulk_create(new)
    return target
