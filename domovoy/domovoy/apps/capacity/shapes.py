"""The JSON shapes stored on a Part (docs/CAPACITY.md), validated with
Pydantic like the job rules."""

from datetime import date
from enum import Enum
from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from domovoy.apps.dmv_user.day_slots import DayCapacity

ALL_WEEKDAYS = list(range(7))

# Monday is 0, as in date.weekday().
Weekday = Annotated[int, Field(ge=0, le=6)]


class SlotLoad(DayCapacity):
    """How much of a person's capacity a phase uses in each part of a day, in %."""


class Phase(BaseModel):
    """One phase of an occurrence: its main days, or the preparation before
    them, or the wrap-up after them."""

    model_config = ConfigDict(extra="forbid")

    days: int = Field(ge=1, le=366)
    # The days inside the phase that count; the others have no load.
    weekdays: list[Weekday] = Field(default_factory=lambda: list(ALL_WEEKDAYS), min_length=1)
    load: SlotLoad

    @field_validator("weekdays")
    @classmethod
    def sorted_and_unique(cls, weekdays: list[int]) -> list[int]:
        return sorted(set(weekdays))

    def counts_on(self, day: date) -> bool:
        return day.weekday() in self.weekdays


class RepeatUnit(str, Enum):
    DAY = "day"
    WEEK = "week"


# A pattern must end, and not too far off: its occurrences are stored.
MAX_OCCURRENCES = 500
MAX_PATTERN_DAYS = 2 * 366


class Repeat(BaseModel):
    """A part repeats every `every` days or weeks from its start date, until a
    date or for a number of occurrences: exactly one of the two."""

    model_config = ConfigDict(extra="forbid")

    every: int = Field(ge=1, le=365)
    unit: RepeatUnit
    until: Optional[date] = None
    count: Optional[int] = Field(default=None, ge=1, le=MAX_OCCURRENCES)

    @model_validator(mode="after")
    def ends_once(self):
        if (self.until is None) == (self.count is None):
            raise ValueError("A pattern ends either on a date or after a number of times")
        return self
