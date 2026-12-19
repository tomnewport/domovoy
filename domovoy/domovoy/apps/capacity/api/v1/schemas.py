from datetime import date, datetime
from typing import Optional

from ninja import Schema
from pydantic import Field, constr, model_validator

from domovoy.apps.capacity.access import Detail
from domovoy.apps.capacity.free import Mode
from domovoy.apps.capacity.models import (
    CommitmentStatus,
    MilestoneAnchor,
    MilestoneReview,
    PhaseName,
)
from domovoy.apps.capacity.patterns import nominal_dates
from domovoy.apps.capacity.plans import Choice
from domovoy.apps.capacity.shapes import Phase, Repeat
from domovoy.apps.capacity.totals import Group
from domovoy.apps.dmv_home.models import CapacitySharing
from domovoy.apps.dmv_user.api.v1.schemas import UserSchema
from domovoy.apps.dmv_user.day_slots import DayCapacity

Name = constr(strip_whitespace=True, min_length=1, max_length=128)
TagName = constr(strip_whitespace=True, min_length=1, max_length=64)
Description = constr(max_length=4000)
# For fields named `date`, which would hide the type inside their class.
Day = date


class PersonSchema(Schema):
    """Someone whose capacity you can see."""

    user: UserSchema
    me: bool
    detail: Detail
    # What they share with you; null for yourself.
    sharing: Optional[CapacitySharing]
    # The homes you share with them.
    home_ids: list[int]


class SlotValues(Schema):
    """Load per slot in % of the slot. Added up over commitments, so it can
    pass 100."""

    morning: int
    afternoon: int
    evening: int


class DayLoadSchema(Schema):
    date: date
    confirmed: SlotValues
    tentative: SlotValues  # tentative work only; add confirmed for the total


class WeekLoadSchema(Schema):
    start: date
    confirmed: Optional[int]
    with_tentative: Optional[int]
    busiest_day: Optional[date]
    busiest_day_confirmed: Optional[int]
    busiest_day_with_tentative: Optional[int]
    out_of_hours: bool
    at_risk: bool


class PersonLoadSchema(Schema):
    user_id: int
    detail: Detail
    normal_capacity: list[DayCapacity]  # Monday first
    days: list[DayLoadSchema]  # only days with load
    weeks: list[WeekLoadSchema]
    commitment_ids: list[int]  # theirs, in the range, that you can see


class CommitmentSummarySchema(Schema):
    id: int
    home_id: int
    home_name: str
    name: str
    status: CommitmentStatus
    tags: list[str]
    can_change: bool


class BarSchema(Schema):
    """One phase of one occurrence, to draw across its days."""

    commitment_id: int
    part_id: int
    occurrence_index: int
    phase: PhaseName
    first: date
    last: date


class MilestoneSchema(Schema):
    id: int
    commitment_id: int
    commitment_name: str
    home_name: str
    part_id: Optional[int]
    part_name: Optional[str]
    occurrence_index: Optional[int]
    name: str
    due_date: date
    review: MilestoneReview
    review_notes: str
    reviewed_by_name: Optional[str]
    reviewed_at: Optional[datetime]
    can_review: bool


class LoadSchema(Schema):
    start: date  # a Monday
    end: date  # a Sunday
    people: list[PersonLoadSchema]
    commitments: list[CommitmentSummarySchema]
    bars: list[BarSchema]
    milestones: list[MilestoneSchema]  # of those commitments, due in the range


class OccurrenceSchema(Schema):
    index: int
    nominal_date: date
    offset_days: int
    length_override: Optional[int]
    cancelled: bool
    start: date


class PartSchema(Schema):
    id: int
    name: str
    start_date: date
    main: Phase
    preparation: Optional[Phase]
    wrap_up: Optional[Phase]
    repeat: Optional[Repeat]
    occurrences: list[OccurrenceSchema]


class MilestoneDefinitionSchema(Schema):
    id: int
    name: str
    anchor: MilestoneAnchor
    offset_days: int
    date: Optional[Day]  # for the `date` anchor
    part_id: Optional[int]  # for the other anchors
    per_occurrence: bool


class CommitmentSchema(Schema):
    id: int
    home_id: int
    home_name: str
    name: str
    description: str
    status: CommitmentStatus
    tags: list[str]
    parts: list[PartSchema]
    milestones: list[MilestoneDefinitionSchema]
    created_by_name: Optional[str]
    updated_by_name: Optional[str]
    created_at: datetime
    updated_at: datetime
    can_change: bool


class PartRequest(Schema):
    """A part to save. With an id, changes that part of the commitment;
    without, adds one."""

    id: Optional[int] = None
    name: Name
    start_date: date
    main: Phase
    preparation: Optional[Phase] = None
    wrap_up: Optional[Phase] = None
    repeat: Optional[Repeat] = None

    @model_validator(mode="after")
    def pattern_fits(self):
        nominal_dates(self.start_date, self.repeat)  # raises a ValueError
        return self


class MilestoneDefinitionRequest(Schema):
    """Where milestones go. With an id, changes that definition; without,
    adds one. Anchored to a `date`, or to a part, given by its position in
    the request's `parts` (or, without `parts`, the commitment's)."""

    id: Optional[int] = None
    name: Name
    anchor: MilestoneAnchor
    offset_days: int = Field(default=0, ge=-366, le=366)
    date: Optional[Day] = None
    part: Optional[int] = Field(default=None, ge=0)
    per_occurrence: bool = False

    @model_validator(mode="after")
    def anchored(self):
        on_date = self.anchor == MilestoneAnchor.DATE
        if on_date != (self.date is not None):
            raise ValueError("Give a date with the anchor `date`, and only then")
        if on_date == (self.part is not None):
            raise ValueError("Give a part for every anchor but `date`")
        return self


class CreateCommitmentRequest(Schema):
    home_id: int
    name: Name
    description: Description = ""
    status: CommitmentStatus = CommitmentStatus.CONFIRMED
    tags: list[TagName] = Field(default_factory=list, max_length=20)
    parts: list[PartRequest] = Field(min_length=1, max_length=50)
    milestones: list[MilestoneDefinitionRequest] = Field(default_factory=list, max_length=50)


class DecisionRequest(Schema):
    """What to do with a varied occurrence a change would move (or, with
    `remove`, confirm removing one that drops off the end)."""

    part_id: int
    index: int  # the occurrence's index before the change
    choice: Choice
    date: Optional[Day] = None  # for `date`

    @model_validator(mode="after")
    def date_for_date(self):
        if (self.choice == Choice.DATE) != (self.date is not None):
            raise ValueError("Give a date with the choice `date`, and only then")
        return self


class UpdateCommitmentRequest(Schema):
    """Only what is given changes. `parts`, if given, is the whole list:
    parts left out are deleted."""

    name: Optional[Name] = None
    description: Optional[Description] = None
    status: Optional[CommitmentStatus] = None
    tags: Optional[list[TagName]] = Field(default=None, max_length=20)
    parts: Optional[list[PartRequest]] = Field(default=None, min_length=1, max_length=50)
    decisions: list[DecisionRequest] = Field(default_factory=list, max_length=1000)
    # The whole list, as for `parts`.
    milestones: Optional[list[MilestoneDefinitionRequest]] = Field(default=None, max_length=50)


class QuestionSchema(Schema):
    """A varied occurrence the change moves or removes."""

    part_id: int
    part_name: str
    index: int
    start: date  # where it is now
    offset_days: int
    length_override: Optional[int]
    cancelled: bool
    removed: bool  # it drops off the end; confirm with `remove`
    # Where each choice puts it; null when removed.
    keep_variation: Optional[date]
    keep_date: Optional[date]
    follow_pattern: Optional[date]
    answered: bool


class PartPlanSchema(Schema):
    part_id: Optional[int]  # null for a new part
    name: str
    # The part has past occurrences: they stay in it, and the change goes to
    # a new part from the first future one.
    split: bool
    kept: int
    moved: int  # occurrences that follow the pattern to a new date
    added: int
    removed: int
    questions: list[QuestionSchema]


class CommitmentEditSchema(Schema):
    applied: bool  # false for a dry run, or with questions unanswered (409)
    plans: list[PartPlanSchema]
    deleted_parts: list[int]
    commitment: Optional[CommitmentSchema]


class OccurrenceChangeRequest(Schema):
    """Vary one occurrence from its pattern. Give `length_override` as null
    to go back to the part's length."""

    start: Optional[date] = None
    length_override: Optional[int] = Field(default=None, ge=1, le=366)
    cancelled: Optional[bool] = None


class HomeChoiceSchema(Schema):
    id: int
    name: str
    member_ids: list[int]


class PreviewRequest(Schema):
    """A draft: a new commitment in `home_id`, or changes to
    `commitment_id`, with the decisions made so far."""

    commitment_id: Optional[int] = None
    home_id: Optional[int] = None
    status: CommitmentStatus = CommitmentStatus.CONFIRMED
    parts: list[PartRequest] = Field(min_length=1, max_length=50)
    decisions: list[DecisionRequest] = Field(default_factory=list, max_length=1000)
    start: date
    end: date

    @model_validator(mode="after")
    def one_target(self):
        if (self.commitment_id is None) == (self.home_id is None):
            raise ValueError("Give either commitment_id or home_id")
        return self


class PreviewPersonSchema(Schema):
    user_id: int
    detail: Detail
    before: list[DayLoadSchema]
    after: list[DayLoadSchema]
    weeks_before: list[WeekLoadSchema]
    weeks_after: list[WeekLoadSchema]


class PreviewSchema(Schema):
    """Each member's load without and with the draft, its bars, and what
    saving it would do to the occurrences. Nothing is saved."""

    start: date
    end: date
    people: list[PreviewPersonSchema]
    bars: list[BarSchema]  # the draft's; commitment_id 0 for a new one, part_id 0 for new parts
    plans: list[PartPlanSchema]


class ReviewRequest(Schema):
    review: MilestoneReview
    notes: Description = ""


class TotalRowSchema(Schema):
    tag: Optional[str]  # null for untagged work
    phase: PhaseName
    confirmed: list[float]  # hours per period
    tentative: list[float]  # tentative work only


class TotalsSchema(Schema):
    start: date  # widened to whole periods
    end: date
    group: Group
    periods: list[date]  # the first day of each
    rows: list[TotalRowSchema]  # by tag, then phase
    # All work, each commitment once (tag rows can add up to more).
    confirmed: list[float]
    tentative: list[float]


class FreeDaySchema(Schema):
    date: date
    # In % of a slot. Overlap: the least among the people; union: the sum.
    normal: SlotValues
    free: SlotValues  # tentative work counted as busy
    maybe: SlotValues  # more free if tentative work doesn't happen
    count: SlotValues  # how many of the people have some free capacity


class FreeWeekSchema(Schema):
    start: date
    free: float  # in slots: the week's free capacity / 100
    maybe: float


class FreeSchema(Schema):
    start: date  # a Monday
    end: date  # a Sunday
    mode: Mode
    people: list[int]
    days: list[FreeDaySchema]  # every day
    weeks: list[FreeWeekSchema]
