"""Commitments: what fills a person's time, for the capacity planner
(docs/CAPACITY.md). Stand-alone: nothing here touches jobs or holidays."""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterator, Optional

from django.contrib.auth import get_user_model
from django.db import models
from django.db.models.functions import Lower

from domovoy.apps.capacity.patterns import nominal_dates
from domovoy.apps.capacity.shapes import Phase, Repeat
from domovoy.apps.dmv_home.models import Home

User = get_user_model()


class Tag(models.Model):
    """A type of work, for totals. Per home; a person's totals merge tags
    with the same name across their homes."""

    home = models.ForeignKey(Home, on_delete=models.CASCADE, related_name="capacity_tags")
    name = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint("home", Lower("name"), name="capacity_tag_unique_per_home"),
        ]

    def __str__(self):
        return self.name


class CommitmentStatus(models.TextChoices):
    CONFIRMED = "confirmed", "Confirmed"
    TENTATIVE = "tentative", "Tentative"  # pencilled in


class Commitment(models.Model):
    """Involves every member of its home."""

    home = models.ForeignKey(Home, on_delete=models.CASCADE, related_name="commitments")
    name = models.CharField(max_length=128)
    description = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=16, choices=CommitmentStatus.choices, default=CommitmentStatus.CONFIRMED
    )
    tags = models.ManyToManyField(Tag, blank=True, related_name="commitments")

    # Others can change your commitments, so record who did.
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class PhaseName(models.TextChoices):
    PREPARATION = "preparation", "Preparation"
    MAIN = "main", "Main"
    WRAP_UP = "wrap_up", "Wrap-up"


@dataclass(frozen=True)
class Span:
    """The days of one phase of one occurrence, first and last included."""

    phase: PhaseName
    first: date
    last: date
    shape: Phase

    def days(self, start: Optional[date] = None, end: Optional[date] = None) -> Iterator[date]:
        """The days that count: inside the span (and start to end, if given),
        on the phase's weekdays."""
        day = max(self.first, start) if start else self.first
        last = min(self.last, end) if end else self.last
        while day <= last:
            if self.shape.counts_on(day):
                yield day
            day += timedelta(days=1)


@dataclass(frozen=True)
class PartShape:
    """A part's phases, parsed once for all its occurrences."""

    main: Phase
    preparation: Optional[Phase] = None
    wrap_up: Optional[Phase] = None

    def spans(self, start: date, length_override: Optional[int] = None) -> list[Span]:
        """The preparation, main and wrap-up days of an occurrence starting on `start`."""
        end = start + timedelta(days=(length_override or self.main.days) - 1)
        spans = []
        if self.preparation:
            spans.append(
                Span(
                    PhaseName.PREPARATION,
                    start - timedelta(days=self.preparation.days),
                    start - timedelta(days=1),
                    self.preparation,
                )
            )
        spans.append(Span(PhaseName.MAIN, start, end, self.main))
        if self.wrap_up:
            spans.append(
                Span(
                    PhaseName.WRAP_UP,
                    end + timedelta(days=1),
                    end + timedelta(days=self.wrap_up.days),
                    self.wrap_up,
                )
            )
        return spans


class Part(models.Model):
    """A single block, or a repeating pattern, with optional preparation
    before each occurrence and wrap-up after it."""

    commitment = models.ForeignKey(Commitment, on_delete=models.CASCADE, related_name="parts")
    name = models.CharField(max_length=128)
    start_date = models.DateField()
    main = models.JSONField()  # Phase
    preparation = models.JSONField(null=True, blank=True)  # Phase
    wrap_up = models.JSONField(null=True, blank=True)  # Phase
    repeat = models.JSONField(null=True, blank=True)  # Repeat; null means once

    class Meta:
        ordering = ["start_date", "id"]

    def __str__(self):
        return f"{self.commitment}: {self.name}"

    def shape(self) -> PartShape:
        return PartShape(
            main=Phase.model_validate(self.main),
            preparation=Phase.model_validate(self.preparation) if self.preparation else None,
            wrap_up=Phase.model_validate(self.wrap_up) if self.wrap_up else None,
        )

    def repeat_rule(self) -> Optional[Repeat]:
        return Repeat.model_validate(self.repeat) if self.repeat else None

    def sync_occurrences(self):
        """Make the stored occurrences match the pattern. Occurrences are
        matched by their position in the series, so a variation stays with
        its occurrence; those past the new end are deleted."""
        dates = nominal_dates(self.start_date, self.repeat_rule())
        existing = {o.index: o for o in self.occurrences.all()}
        changed, new = [], []
        for index, nominal in enumerate(dates):
            occurrence = existing.get(index)
            if occurrence is None:
                new.append(Occurrence(part=self, index=index, nominal_date=nominal))
            elif occurrence.nominal_date != nominal:
                occurrence.nominal_date = nominal
                changed.append(occurrence)
        Occurrence.objects.bulk_create(new)
        Occurrence.objects.bulk_update(changed, ["nominal_date"])
        self.occurrences.filter(index__gte=len(dates)).delete()


class Occurrence(models.Model):
    """One instance of a part, stored so it can vary from the pattern.

    A variation is kept as an offset from where the pattern puts it, against
    its position in the series, so it survives changes to the pattern."""

    part = models.ForeignKey(Part, on_delete=models.CASCADE, related_name="occurrences")
    index = models.PositiveIntegerField()
    nominal_date = models.DateField()
    offset_days = models.IntegerField(default=0)
    length_override = models.PositiveSmallIntegerField(null=True, blank=True)
    cancelled = models.BooleanField(default=False)

    class Meta:
        ordering = ["part", "index"]
        constraints = [
            models.UniqueConstraint("part", "index", name="capacity_occurrence_unique_index"),
        ]

    def __str__(self):
        return f"{self.part} #{self.index}"

    @property
    def start(self) -> date:
        return self.nominal_date + timedelta(days=self.offset_days)

    def spans(self, shape: PartShape) -> list[Span]:
        """Its preparation, main and wrap-up days; `shape` is its part's."""
        if self.cancelled:
            return []
        return shape.spans(self.start, self.length_override)
