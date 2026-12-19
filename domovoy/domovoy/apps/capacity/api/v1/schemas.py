from datetime import date, datetime
from typing import Optional

from ninja import Schema
from pydantic import Field, constr, model_validator

from domovoy.apps.capacity.access import Detail
from domovoy.apps.capacity.models import CommitmentStatus, PhaseName
from domovoy.apps.capacity.patterns import nominal_dates
from domovoy.apps.capacity.shapes import Phase, Repeat
from domovoy.apps.dmv_home.models import CapacitySharing
from domovoy.apps.dmv_user.api.v1.schemas import UserSchema
from domovoy.apps.dmv_user.day_slots import DayCapacity

Name = constr(strip_whitespace=True, min_length=1, max_length=128)
TagName = constr(strip_whitespace=True, min_length=1, max_length=64)
Description = constr(max_length=4000)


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


class BarSchema(Schema):
    """One phase of one occurrence, to draw across its days."""

    commitment_id: int
    part_id: int
    occurrence_index: int
    phase: PhaseName
    first: date
    last: date


class LoadSchema(Schema):
    start: date  # a Monday
    end: date  # a Sunday
    people: list[PersonLoadSchema]
    commitments: list[CommitmentSummarySchema]
    bars: list[BarSchema]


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


class CommitmentSchema(Schema):
    id: int
    home_id: int
    home_name: str
    name: str
    description: str
    status: CommitmentStatus
    tags: list[str]
    parts: list[PartSchema]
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


class CreateCommitmentRequest(Schema):
    home_id: int
    name: Name
    description: Description = ""
    status: CommitmentStatus = CommitmentStatus.CONFIRMED
    tags: list[TagName] = Field(default_factory=list, max_length=20)
    parts: list[PartRequest] = Field(min_length=1, max_length=50)


class UpdateCommitmentRequest(Schema):
    """Only what is given changes. `parts`, if given, is the whole list:
    parts left out are deleted."""

    name: Optional[Name] = None
    description: Optional[Description] = None
    status: Optional[CommitmentStatus] = None
    tags: Optional[list[TagName]] = Field(default=None, max_length=20)
    parts: Optional[list[PartRequest]] = Field(default=None, min_length=1, max_length=50)
