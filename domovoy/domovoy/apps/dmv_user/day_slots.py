"""The three parts of a person's day, and how much of each they normally
have available. Used by the capacity planner (docs/CAPACITY.md).

Stored as JSON on DmvUser and validated here, like the job rules.
"""

from datetime import date, datetime, time
from enum import Enum
from functools import cache
from zoneinfo import ZoneInfo, available_timezones

from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator


class Slot(str, Enum):
    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"


SLOTS = [Slot.MORNING, Slot.AFTERNOON, Slot.EVENING]


class SlotTime(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: time
    end: time

    @property
    def hours(self) -> float:
        today = date.today()
        return (datetime.combine(today, self.end) - datetime.combine(today, self.start)).seconds / 3600


class SlotTimes(BaseModel):
    """When each part of the day is, in the person's own timezone. In order,
    not overlapping, within one day."""

    model_config = ConfigDict(extra="forbid")

    morning: SlotTime = SlotTime(start=time(8), end=time(13))
    afternoon: SlotTime = SlotTime(start=time(13), end=time(18))
    evening: SlotTime = SlotTime(start=time(18), end=time(23))

    @model_validator(mode="after")
    def in_order(self):
        previous_end = time(0)
        for slot in SLOTS:
            times = getattr(self, slot.value)
            if times.start >= times.end:
                raise ValueError(f"The {slot.value} must end after it starts")
            if times.start < previous_end:
                raise ValueError(f"The {slot.value} overlaps the part of the day before it")
            previous_end = times.end
        return self

    def hours(self, slot: Slot) -> float:
        return getattr(self, slot.value).hours


Percent = Field(ge=0, le=100)


class DayCapacity(BaseModel):
    """How much of each part of a day is normally available, in %."""

    model_config = ConfigDict(extra="forbid")

    morning: int = Percent
    afternoon: int = Percent
    evening: int = Percent

    def get(self, slot: Slot) -> int:
        return getattr(self, slot.value)


WEEKDAY = DayCapacity(morning=100, afternoon=100, evening=50)
WEEKEND = DayCapacity(morning=0, afternoon=0, evening=0)


class NormalCapacity(RootModel[list[DayCapacity]]):
    """Monday first: seven days."""

    root: list[DayCapacity] = Field(
        default_factory=lambda: [WEEKDAY.model_copy() for _ in range(5)]
        + [WEEKEND.model_copy() for _ in range(2)],
        min_length=7,
        max_length=7,
    )

    def on(self, day: date) -> DayCapacity:
        return self.root[day.weekday()]


def default_slot_times() -> dict:
    return SlotTimes().model_dump(mode="json")


def default_normal_capacity() -> list:
    return NormalCapacity().model_dump(mode="json")


@cache
def timezone_names() -> frozenset[str]:
    return frozenset(available_timezones())


def valid_timezone(name: str) -> str:
    if name not in timezone_names():
        raise ValueError(f"Unknown timezone: {name}")
    ZoneInfo(name)
    return name
