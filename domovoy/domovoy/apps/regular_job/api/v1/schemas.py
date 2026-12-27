from datetime import date, datetime
from typing import Optional

from ninja import Field, ModelSchema, Schema

from domovoy.apps.regular_job.models import (
    CriticalityLevel,
    RegularJobDefinition,
    RegularJobInstance,
)
from pydantic import constr, model_validator

from domovoy.apps.regular_job.rules import Ruleset, RuleComputeResult
from domovoy.apps.regular_job.stats import HomeStatistics


class JobCompletionSchema(Schema):
    """One completed job, for activity feeds."""

    id: int
    job_id: int
    job_name: str
    home_id: int
    value: int  # points earned
    completed_by_id: int
    completed_at: datetime
    due_at: Optional[datetime]
    on_time: Optional[bool]  # completed by the end of its due date; None if it had none


class RegularJobInstanceSchema(ModelSchema):
    class Meta:
        model = RegularJobInstance
        fields = [
            "id",
            "job",
            "value",
            "completed_by",
            "assigned_at",
            "can_start_at",
            "due_at",
            "completed_at"
        ]

class RegularJobDefinitionSchema(ModelSchema):
    rules: Ruleset
    # The one-off job that has to be done before this one can be, while it
    # hasn't been; null once it has (or if there's none).
    waiting_for: Optional[int]

    @staticmethod
    def resolve_waiting_for(obj):
        prerequisite = obj.waiting_for
        return prerequisite.id if prerequisite else None

    class Meta:
        model = RegularJobDefinition
        fields = [
            "id",
            "home",
            "kind",
            "active",
            "blocked_by",
            "name",
            "description",
            "open_for_days",
            "criticality",
            "cycle_days",
            "value_min",
            "value_max",
            "value_default",
            "next_assigned_to",
            "next_assigned_date",
            "next_assigned_start_date",
            "next_assigned_due_date",
        ]


class JobPaceSchema(Schema):
    """How often a job has been done: counts over the last 30, 90 and 365
    days and all time, and against how often its rules intended over the
    same period (see cycle.pace)."""

    job_id: int
    done_30: int  # times done in the last 30 days
    done_90: int
    done_365: int
    done_all: int  # since it was first done
    # Against the schedule; all null for a job without rules or never done.
    since: Optional[date]  # the period's start: a year ago, or when it was first done
    intended: Optional[int]  # times the rules scheduled it (in season only)
    done: Optional[int]  # times it was done
    # intended / done: 1 on schedule, 2 done half as often as intended, 0.5
    # twice as often. Null if it wasn't done at all in the period.
    ratio: Optional[float]


class ClaimResponse(Schema):
    value: int
    statistics: HomeStatistics
    result: Optional[RuleComputeResult]
    # The job after the claim (next assignee and dates), so the client can
    # show it straight away instead of the occurrence just done.
    definition: RegularJobDefinitionSchema


class CreateRegularJobDefinitionRequest(Schema):
    name: constr(min_length=5, max_length=100)
    description: constr(max_length=1000)
    value_max: int
    value_min: int
    value_default: int


class CreateRegularJobInstanceRequest(Schema):
    value: Optional[int] = None
    # Which occurrence is being completed: the job's `next_assigned_date` as
    # the client last saw it. Every claim, snooze or reassignment sets a new
    # one (the due date can stay the same: a daily job done early is due
    # "tomorrow" again), so if it has changed the occurrence was already dealt
    # with and the claim is refused with 409. A repeated or retried claim
    # can't count twice. Omitted: complete whatever occurrence is current.
    assigned_at: Optional[datetime] = None


class OneOffJobRequest(Schema):
    """A one-off job, as created or edited. Anyone in the home can do it."""

    name: constr(strip_whitespace=True, min_length=1, max_length=128)
    description: constr(max_length=1000) = ""
    value: int = Field(60, ge=0, le=1000)  # points for doing it
    priority: CriticalityLevel = CriticalityLevel.MEDIUM
    # Optional dates (in the home's time): it shows as coming up until the
    # start date, and is overdue after the deadline.
    start_date: Optional[date] = None
    due_date: Optional[date] = None
    # Another one-off job in the same home that has to be done first.
    blocked_by: Optional[int] = None

    @model_validator(mode="after")
    def deadline_after_start(self):
        if self.start_date and self.due_date and self.due_date < self.start_date:
            raise ValueError("The deadline can't be before the start date")
        return self


class RegularJobDefinitionEditSchema(Schema):
    name: Optional[str] = None
    description: Optional[str] = None
    open_for_days: Optional[int] = None
    criticality: Optional[CriticalityLevel] = None
    rules: Optional[Ruleset] = None
    value_min: Optional[int] = None
    value_max: Optional[int] = None
    value_default: Optional[int] = None
