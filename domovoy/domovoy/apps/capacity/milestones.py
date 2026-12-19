"""Keeping milestones in step with their commitment (docs/CAPACITY.md).

A definition makes one milestone, or one per occurrence of its part. The
milestone rows hold the reviews, so they are matched rather than recreated:
by occurrence for each occurrence, and as the single row otherwise."""

from datetime import date, timedelta
from typing import Optional

from domovoy.apps.capacity.models import (
    Commitment,
    Milestone,
    MilestoneAnchor,
    MilestoneDefinition,
    Occurrence,
    Part,
    PhaseName,
    Span,
)


def anchor_date(anchor: MilestoneAnchor, spans: list[Span]) -> date:
    """The day an occurrence's anchor falls on. Without a preparation (or
    wrap-up), its start (or end) is the main phase's."""
    by_phase = {span.phase: span for span in spans}
    main = by_phase[PhaseName.MAIN]
    if anchor == MilestoneAnchor.PREPARATION_START:
        return by_phase.get(PhaseName.PREPARATION, main).first
    if anchor == MilestoneAnchor.OCCURRENCE_START:
        return main.first
    if anchor == MilestoneAnchor.OCCURRENCE_END:
        return main.last
    if anchor == MilestoneAnchor.WRAP_UP_END:
        return by_phase.get(PhaseName.WRAP_UP, main).last
    raise ValueError(f"No anchor date for {anchor}")


def wanted(definition: MilestoneDefinition, part: Optional[Part]) -> list[tuple[Optional[Occurrence], date]]:
    """The milestones a definition should have: (occurrence, due date)."""
    offset = timedelta(days=definition.offset_days)
    if definition.anchor == MilestoneAnchor.DATE:
        return [(None, definition.date + offset)]
    shape = part.shape()
    occurrences = [o for o in part.occurrences.all() if not o.cancelled]
    if not definition.per_occurrence:
        occurrences = occurrences[:1]
    return [(o, anchor_date(definition.anchor, o.spans(shape)) + offset) for o in occurrences]


def sync_milestones(commitment: Commitment):
    """Create, move and delete a commitment's milestones to match its
    definitions and occurrences. Reviews stay with their milestone."""
    parts = {p.id: p for p in commitment.parts.prefetch_related("occurrences")}
    definitions = commitment.milestone_definitions.prefetch_related("milestones")
    create, update, delete = [], [], []
    for definition in definitions:
        targets = wanted(definition, parts.get(definition.part_id))
        rows = list(definition.milestones.all())
        if definition.per_occurrence and definition.anchor != MilestoneAnchor.DATE:
            by_occurrence = {m.occurrence_id: m for m in rows}
            matched = [(by_occurrence.pop(o.id, None), o, due) for o, due in targets]
            delete += by_occurrence.values()
        else:
            matched = [(rows[0] if rows else None, o, due) for o, due in targets]
            delete += rows[len(matched):]
        for row, occurrence, due in matched:
            if row is None:
                create.append(Milestone(definition=definition, occurrence=occurrence, due_date=due))
            elif row.occurrence_id != (occurrence and occurrence.id) or row.due_date != due:
                row.occurrence, row.due_date = occurrence, due
                update.append(row)
    Milestone.objects.filter(id__in=[m.id for m in delete]).delete()
    Milestone.objects.bulk_update(update, ["occurrence", "due_date"])
    Milestone.objects.bulk_create(create)


def split_definitions(old: Part, new: Part, kept: list[Occurrence]):
    """A part split in two (docs/CAPACITY.md, "Editing patterns"): its
    definitions carry on in the new part, and copies stay with the old part
    and the milestones of its past occurrences, reviews and all."""
    for definition in old.milestone_definitions.all():
        copy = MilestoneDefinition.objects.create(
            commitment_id=definition.commitment_id,
            part=old,
            name=definition.name,
            anchor=definition.anchor,
            offset_days=definition.offset_days,
            date=definition.date,
            per_occurrence=definition.per_occurrence,
        )
        definition.milestones.filter(occurrence__in=kept).update(definition=copy)
        definition.part = new
        definition.save(update_fields=["part"])
