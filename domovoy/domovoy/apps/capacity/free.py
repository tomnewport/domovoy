"""Shared free time (docs/CAPACITY.md, "Shared free time").

Per slot, a person's free capacity is their normal capacity less their load,
never below 0, in % of the slot. Tentative work counts as busy; `maybe` is
what more would be free if it doesn't happen.

- Overlap, for a team project: the least free among the people.
- Union, for work done largely asynchronously: their free capacity added up,
  with how many of them have any.

Only each person's load per slot goes in, which every sharing level shows,
so this works for everyone the viewer can see, and says nothing about
commitments."""

from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum

from domovoy.apps.capacity.access import Person, Viewer
from domovoy.apps.capacity.load import DayLoad, load_for
from domovoy.apps.dmv_user.day_slots import SLOTS


class Mode(str, Enum):
    OVERLAP = "overlap"
    UNION = "union"


@dataclass
class FreeDay:
    normal: list[int]  # overlap: the least normal capacity; union: the sum
    free: list[int]
    maybe: list[int]  # more free if tentative work doesn't happen
    count: list[int]  # how many people have some free capacity


@dataclass
class FreeWeek:
    start: date
    free: float  # in slots: the week's free capacity / 100
    maybe: float


@dataclass
class Free:
    start: date
    end: date
    mode: Mode
    days: dict[date, FreeDay]
    weeks: list[FreeWeek]


def free_for(viewer: Viewer, people: list[Person], start: date, end: date, mode: Mode) -> Free:
    report = load_for(viewer, people, start, end)
    days = {}
    day = report.start
    while day <= report.end:
        normal, sure, upto = [], [], []
        for person in report.people:
            capacity = person.normal.on(day)
            load = person.days.get(day, DayLoad())
            normal.append([capacity.get(slot) for slot in SLOTS])
            sure.append(
                [max(0, n - c - t) for n, c, t in zip(normal[-1], load.confirmed, load.tentative)]
            )
            upto.append([max(0, n - c) for n, c in zip(normal[-1], load.confirmed)])
        combine = min if mode == Mode.OVERLAP else sum
        free = [combine(values) for values in zip(*sure)]
        days[day] = FreeDay(
            normal=[combine(values) for values in zip(*normal)],
            free=free,
            maybe=[combine(values) - f for values, f in zip(zip(*upto), free)],
            count=[sum(1 for value in values if value > 0) for values in zip(*sure)],
        )
        day += timedelta(days=1)

    weeks = []
    monday = report.start
    while monday <= report.end:
        week = [days[monday + timedelta(days=i)] for i in range(7)]
        weeks.append(
            FreeWeek(
                start=monday,
                free=round(sum(sum(d.free) for d in week) / 100, 2),
                maybe=round(sum(sum(d.maybe) for d in week) / 100, 2),
            )
        )
        monday += timedelta(days=7)
    return Free(report.start, report.end, mode, days, weeks)
