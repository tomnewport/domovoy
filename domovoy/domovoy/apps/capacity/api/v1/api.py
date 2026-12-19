"""The capacity planner (docs/CAPACITY.md). What each person sees is decided
by `capacity.access.Viewer`."""

from datetime import date, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone
from django.db.models import Prefetch
from django.http import HttpRequest
from ninja import Query, Router
from ninja.errors import HttpError

from domovoy.apps.capacity.access import Detail, Viewer
from domovoy.apps.capacity.api.v1.schemas import (
    CommitmentEditSchema,
    CommitmentSchema,
    CreateCommitmentRequest,
    DecisionRequest,
    FreeSchema,
    HomeChoiceSchema,
    LoadSchema,
    MilestoneDefinitionRequest,
    MilestoneSchema,
    OccurrenceChangeRequest,
    PartRequest,
    PersonSchema,
    PreviewRequest,
    PreviewSchema,
    ReviewRequest,
    TotalsSchema,
    UpdateCommitmentRequest,
)
from domovoy.apps.capacity.free import Mode, free_for
from domovoy.apps.capacity.load import MAX_RANGE_DAYS, Source, load_for
from domovoy.apps.capacity.milestones import sync_milestones
from domovoy.apps.capacity.models import (
    Commitment,
    Milestone,
    MilestoneDefinition,
    MilestoneReview,
    Occurrence,
    Part,
    Tag,
)
from domovoy.apps.capacity.plans import Choice, Decision, PartChange, PartPlan, apply, plan_part
from domovoy.apps.capacity.totals import Group, tags_of, totals_for
from domovoy.apps.dmv_home.models import Home
from domovoy.apps.dmv_user.day_slots import SLOTS
from domovoy.security.session_key import SessionHeader

capacity_v1_router = Router(tags=["Capacity"], auth=[SessionHeader()])


@capacity_v1_router.get("people", response={200: list[PersonSchema]})
def list_people(request: HttpRequest):
    """You, and the members of your homes that have the planner on."""
    viewer = Viewer(request.user)
    return [
        {
            "user": p.user,
            "me": p.user.id == request.user.id,
            "detail": p.detail,
            "sharing": p.sharing,
            "home_ids": p.home_ids,
        }
        for p in viewer.people.values()
    ]


def slot_values(values: list[int]) -> dict:
    return {slot.value: value for slot, value in zip(SLOTS, values)}


def days_out(days) -> list[dict]:
    return [
        {
            "date": day,
            "confirmed": slot_values(load.confirmed),
            "tentative": slot_values(load.tentative),
        }
        for day, load in days.items()
    ]


def bars_out(placed) -> list[dict]:
    return [
        {
            "commitment_id": p.commitment.id or 0,
            "part_id": p.part_id or 0,
            "occurrence_index": p.occurrence.index,
            "phase": p.span.phase,
            "first": p.span.first,
            "last": p.span.last,
        }
        for p in placed
    ]


def check_range(start: date, end: date):
    if end < start:
        raise HttpError(400, "The range ends before it starts")
    if (end - start).days > MAX_RANGE_DAYS:
        raise HttpError(400, "The range is too long")


@capacity_v1_router.get("load", response={200: LoadSchema})
def get_load(
    request: HttpRequest,
    start: date,
    end: date,
    people: Optional[list[int]] = Query(None),
    tag: Optional[str] = None,
):
    """Load per day and slot, and weekly utilisation, for `people` (by
    default, you) from `start` to `end`, widened to whole weeks. With `tag`,
    only work with that tag, and only for people who share more than their
    load.

    Totals always count every home a person belongs to. Commitments and their
    bars are included only where you may see them in full."""
    check_range(start, end)
    viewer = Viewer(request.user)
    persons = [viewer.person(user_id) for user_id in dict.fromkeys(people or [request.user.id])]
    if tag:
        for person in persons:
            in_full(person)
    report = load_for(viewer, persons, start, end, tag=tag)
    return {
        "start": report.start,
        "end": report.end,
        "people": [
            {
                "user_id": p.person.user.id,
                "detail": p.person.detail,
                "normal_capacity": p.normal.root,
                "days": days_out(p.days),
                "weeks": p.weeks,
                "commitment_ids": p.commitment_ids,
            }
            for p in report.people
        ],
        "commitments": [
            {
                "id": c.id,
                "home_id": c.home_id,
                "home_name": c.home.name,
                "name": c.name,
                "status": c.status,
                "tags": sorted(t.name for t in c.tags.all()),
                "can_change": viewer.can_change(c),
            }
            for c in report.commitments
        ],
        "bars": bars_out(report.placed),
        "milestones": milestones_out(
            milestones_of(viewer, [p.user.id for p in persons], tag=tag).filter(
                due_date__range=(report.start, report.end)
            ),
            viewer,
        ),
    }


def in_full(person):
    """403 unless the viewer may see what the person's time goes on."""
    if person.detail != Detail.FULL:
        raise HttpError(403, f"{person.user.name_short} shares how busy they are, not what with")
    return person


def milestones_of(
    viewer: Viewer, user_ids: Optional[list[int]] = None, tag: Optional[str] = None
):
    """The milestones of the commitments the viewer can see in full (that
    involve any of these people, and have this tag)."""
    commitments = viewer.visible_commitments()
    if user_ids is not None:
        commitments = commitments.filter(home__memberships__user_id__in=user_ids)
    if tag:
        commitments = commitments.filter(tags__name__iexact=tag)
    return Milestone.objects.filter(definition__commitment__in=commitments).select_related(
        "definition__commitment__home", "definition__part", "occurrence", "reviewed_by"
    )


def milestones_out(milestones, viewer: Viewer) -> list[dict]:
    return [
        {
            "id": m.id,
            "commitment_id": m.definition.commitment_id,
            "commitment_name": m.definition.commitment.name,
            "home_name": m.definition.commitment.home.name,
            "part_id": m.definition.part_id,
            "part_name": m.definition.part.name if m.definition.part else None,
            "occurrence_index": m.occurrence.index if m.occurrence else None,
            "name": m.definition.name,
            "due_date": m.due_date,
            "review": m.review,
            "review_notes": m.review_notes,
            "reviewed_by_name": m.reviewed_by.name_short if m.reviewed_by else None,
            "reviewed_at": m.reviewed_at,
            "can_review": viewer.can_change(m.definition.commitment),
        }
        for m in milestones
    ]


def with_details(commitments):
    return commitments.select_related("home", "created_by", "updated_by").prefetch_related(
        "tags",
        "milestone_definitions",
        Prefetch("parts", queryset=Part.objects.prefetch_related("occurrences")),
    )


def commitment_out(commitment: Commitment, viewer: Viewer) -> dict:
    return {
        "id": commitment.id,
        "home_id": commitment.home_id,
        "home_name": commitment.home.name,
        "name": commitment.name,
        "description": commitment.description,
        "status": commitment.status,
        "tags": sorted(t.name for t in commitment.tags.all()),
        "parts": [
            {
                "id": part.id,
                "name": part.name,
                "start_date": part.start_date,
                "main": part.main,
                "preparation": part.preparation,
                "wrap_up": part.wrap_up,
                "repeat": part.repeat,
                "occurrences": [
                    {
                        "index": o.index,
                        "nominal_date": o.nominal_date,
                        "offset_days": o.offset_days,
                        "length_override": o.length_override,
                        "cancelled": o.cancelled,
                        "start": o.start,
                    }
                    for o in part.occurrences.all()
                ],
            }
            for part in commitment.parts.all()
        ],
        "milestones": [
            {
                "id": d.id,
                "name": d.name,
                "anchor": d.anchor,
                "offset_days": d.offset_days,
                "date": d.date,
                "part_id": d.part_id,
                "per_occurrence": d.per_occurrence,
            }
            for d in commitment.milestone_definitions.all()
        ],
        "created_by_name": commitment.created_by.name_short if commitment.created_by else None,
        "updated_by_name": commitment.updated_by.name_short if commitment.updated_by else None,
        "created_at": commitment.created_at,
        "updated_at": commitment.updated_at,
        "can_change": viewer.can_change(commitment),
    }


def reloaded(commitment_id: int, viewer: Viewer) -> dict:
    return commitment_out(with_details(Commitment.objects).get(id=commitment_id), viewer)


@capacity_v1_router.get("commitments", response={200: list[CommitmentSchema]})
def list_commitments(
    request: HttpRequest, home_id: Optional[int] = None, person: Optional[int] = None
):
    """The commitments you may see in full: those of your homes, and all
    those of anyone sharing more than their load with you. Narrow them to one
    home, or to those involving one person."""
    viewer = Viewer(request.user)
    commitments = viewer.visible_commitments()
    if home_id is not None:
        commitments = commitments.filter(home_id=home_id)
    if person is not None:
        viewer.person(person)
        commitments = commitments.filter(home__memberships__user_id=person)
    return [commitment_out(c, viewer) for c in with_details(commitments.order_by("id"))]


@capacity_v1_router.get("commitments/{commitment_id}", response={200: CommitmentSchema})
def get_commitment(request: HttpRequest, commitment_id: int):
    viewer = Viewer(request.user)
    return reloaded(viewer.commitment(commitment_id).id, viewer)


def set_tags(commitment: Commitment, names: list[str]):
    """Tags are per home, matched by name whatever the case."""
    tags = {}
    for name in names:
        if name.lower() in tags:
            continue
        tag = Tag.objects.filter(home=commitment.home, name__iexact=name).first()
        tags[name.lower()] = tag or Tag.objects.create(home=commitment.home, name=name)
    commitment.tags.set(tags.values())


def today_for(user) -> date:
    """Today where the user is: what's past doesn't move."""
    return timezone.now().astimezone(ZoneInfo(user.timezone)).date()


def change_of(given: PartRequest) -> PartChange:
    return PartChange(
        name=given.name,
        start_date=given.start_date,
        main=given.main,
        preparation=given.preparation,
        wrap_up=given.wrap_up,
        repeat=given.repeat,
    )


def plan_parts(
    commitment: Optional[Commitment],
    parts: list[PartRequest],
    decisions: list[DecisionRequest],
    today: date,
) -> tuple[list[tuple[Optional[Part], PartPlan]], list[Part]]:
    """A plan for each part given, and the stored parts left out (to delete)."""
    existing = (
        {p.id: p for p in commitment.parts.prefetch_related("occurrences")} if commitment else {}
    )
    by_occurrence = {
        (d.part_id, d.index): Decision(d.part_id, d.index, d.choice, d.date) for d in decisions
    }
    plans = []
    for given in parts:
        if given.id is not None and given.id not in existing:
            raise HttpError(400, f"Part {given.id} is not part of this commitment")
        part = existing.get(given.id) if given.id is not None else None
        plans.append((part, plan_part(part, change_of(given), by_occurrence, today)))
    given_ids = {given.id for given in parts}
    return plans, [p for pid, p in existing.items() if pid not in given_ids]


def plans_out(plans: list[tuple[Optional[Part], PartPlan]]) -> list[dict]:
    out = []
    for _, plan in plans:
        unanswered = {id(q) for q in plan.unanswered}
        out.append(
            {
                "part_id": plan.part_id,
                "name": plan.change.name,
                "split": plan.split,
                "kept": plan.kept,
                "moved": plan.moved,
                "added": plan.added,
                "removed": plan.removed,
                "questions": [
                    {
                        "part_id": plan.part_id,
                        "part_name": plan.change.name,
                        "index": q.index,
                        "start": q.start,
                        "offset_days": q.offset_days,
                        "length_override": q.length_override,
                        "cancelled": q.cancelled,
                        "removed": q.nominal_date is None,
                        "keep_variation": q.outcome(Choice.KEEP_VARIATION, None),
                        "keep_date": q.outcome(Choice.KEEP_DATE, None),
                        "follow_pattern": q.outcome(Choice.FOLLOW_PATTERN, None),
                        "answered": id(q) not in unanswered,
                    }
                    for q in plan.questions
                ],
            }
        )
    return out


def check_milestones(
    commitment: Optional[Commitment], given: list[MilestoneDefinitionRequest], parts: int
) -> dict[int, MilestoneDefinition]:
    """The definitions the request may change, by id; 400 for a part that
    isn't in the list or a definition that isn't the commitment's."""
    existing = {d.id: d for d in commitment.milestone_definitions.all()} if commitment else {}
    for definition in given:
        if definition.part is not None and definition.part >= parts:
            raise HttpError(400, f"Milestone {definition.name!r} names part {definition.part}")
        if definition.id is not None and definition.id not in existing:
            raise HttpError(400, f"Milestone {definition.id} is not part of this commitment")
    return existing


def save_definitions(
    commitment: Commitment,
    given: list[MilestoneDefinitionRequest],
    parts: list[Part],
    existing: dict[int, MilestoneDefinition],
):
    for definition in given:
        row = existing.get(definition.id) if definition.id is not None else None
        row = row or MilestoneDefinition(commitment=commitment)
        row.name = definition.name
        row.anchor = definition.anchor
        row.offset_days = definition.offset_days
        row.date = definition.date
        row.part = parts[definition.part] if definition.part is not None else None
        row.per_occurrence = definition.per_occurrence
        row.save()


@capacity_v1_router.post("commitments", response={200: CommitmentSchema})
@transaction.atomic
def create_commitment(request: HttpRequest, body: CreateCommitmentRequest):
    """In a home with the planner on that you can edit, or in the
    single-person home of someone who shares read-write with you."""
    viewer = Viewer(request.user)
    home = viewer.home_to_add_to(body.home_id)
    commitment = Commitment.objects.create(
        home=home,
        name=body.name,
        description=body.description,
        status=body.status,
        created_by=request.user,
        updated_by=request.user,
    )
    set_tags(commitment, body.tags)
    check_milestones(None, body.milestones, len(body.parts))
    parts = []
    for given in body.parts:
        if given.id is not None:
            raise HttpError(400, "New parts have no id")
        plan = plan_part(None, change_of(given), {}, today_for(request.user))
        parts.append(apply(plan, Part(commitment=commitment)))
    save_definitions(commitment, body.milestones, parts, {})
    sync_milestones(commitment)
    return reloaded(commitment.id, viewer)


@capacity_v1_router.patch(
    "commitments/{commitment_id}",
    response={200: CommitmentEditSchema, 409: CommitmentEditSchema},
)
@transaction.atomic
def update_commitment(
    request: HttpRequest, commitment_id: int, body: UpdateCommitmentRequest, dry_run: bool = False
):
    """Change a commitment. With `parts`, each part's occurrences are planned
    first (docs/CAPACITY.md, "Editing patterns"): occurrences that never
    varied follow a changed pattern; varied ones it would move or remove need
    a decision in `decisions`. Without one for each, nothing is saved and the
    answer is 409 with the questions. `dry_run` only plans."""
    viewer = Viewer(request.user)
    commitment = viewer.commitment(commitment_id, change=True)
    plans, deleted = ([], [])
    if body.parts is not None:
        plans, deleted = plan_parts(
            commitment, body.parts, body.decisions, today_for(request.user)
        )
    if body.milestones is not None:
        count = len(body.parts) if body.parts is not None else commitment.parts.count()
        definitions = check_milestones(commitment, body.milestones, count)
    result = {"applied": False, "plans": plans_out(plans), "deleted_parts": [p.id for p in deleted]}
    if dry_run:
        return 200, {**result, "commitment": None}
    if any(plan.unanswered for _, plan in plans):
        return 409, {**result, "commitment": None}

    for name in ("name", "description", "status"):
        if (value := getattr(body, name)) is not None:
            setattr(commitment, name, value)
    commitment.updated_by = request.user
    commitment.save()
    if body.tags is not None:
        set_tags(commitment, body.tags)
    if body.milestones is not None:
        # Before the parts, so a split doesn't keep a copy of one dropped.
        listed = {d.id for d in body.milestones}
        MilestoneDefinition.objects.filter(
            id__in=[i for i in definitions if i not in listed]
        ).delete()
    for part in deleted:
        part.delete()
    parts = [apply(plan, part or Part(commitment=commitment)) for part, plan in plans]
    if body.milestones is not None:
        if body.parts is None:
            parts = list(commitment.parts.all())
        save_definitions(commitment, body.milestones, parts, definitions)
    sync_milestones(commitment)
    return 200, {**result, "applied": True, "commitment": reloaded(commitment.id, viewer)}


@capacity_v1_router.patch(
    "parts/{part_id}/occurrences/{index}", response={200: CommitmentSchema}
)
@transaction.atomic
def change_occurrence(
    request: HttpRequest, part_id: int, index: int, body: OccurrenceChangeRequest
):
    """Move one occurrence (`start`), change its length, or cancel it. The
    pattern stays as it is."""
    viewer = Viewer(request.user)
    occurrence = Occurrence.objects.filter(
        part_id=part_id, index=index, part__commitment__home_id__in=viewer.detail_home_ids
    ).first()
    if occurrence is None:
        raise HttpError(404, "Occurrence not found")
    commitment = viewer.commitment(occurrence.part.commitment_id, change=True)
    if body.start is not None:
        occurrence.offset_days = (body.start - occurrence.nominal_date).days
    if "length_override" in body.model_fields_set:
        occurrence.length_override = body.length_override
    if body.cancelled is not None:
        occurrence.cancelled = body.cancelled
    occurrence.save()
    commitment.updated_by = request.user
    commitment.save(update_fields=["updated_by", "updated_at"])
    sync_milestones(commitment)
    return reloaded(commitment.id, viewer)


@capacity_v1_router.delete("commitments/{commitment_id}", response={200: None})
def delete_commitment(request: HttpRequest, commitment_id: int):
    Viewer(request.user).commitment(commitment_id, change=True).delete()


@capacity_v1_router.get("homes", response={200: list[HomeChoiceSchema]})
def list_homes(request: HttpRequest):
    """The homes you can add commitments to: those you can edit, and the
    single-person homes of anyone sharing read-write with you, with the
    planner on."""
    viewer = Viewer(request.user)
    homes = (
        Home.objects.filter(id__in=viewer.write_home_ids, capacity_enabled=True)
        .prefetch_related("memberships")
        .order_by("name")
    )
    return [
        {"id": h.id, "name": h.name, "member_ids": [m.user_id for m in h.memberships.all()]}
        for h in homes
    ]


def draft_source(commitment: Commitment, plans) -> Source:
    """The draft as load.py expands it: unsaved occurrences, and for a split
    part, its past occurrences as they are."""
    parts = []
    for part, plan in plans:
        if plan.split:
            kept = sorted(part.occurrences.all(), key=lambda o: o.index)[: plan.kept]
            parts.append((part.id, part.shape(), kept))
        occurrences = [
            Occurrence(
                index=p.index,
                nominal_date=p.nominal_date,
                offset_days=p.offset_days,
                length_override=p.length_override,
                cancelled=p.cancelled,
            )
            for p in plan.occurrences
        ]
        part_id = None if plan.split or part is None else part.id
        parts.append((part_id, plan.change.shape(), occurrences))
    return Source(commitment, parts)


@capacity_v1_router.post("preview", response={200: PreviewSchema})
def preview(request: HttpRequest, body: PreviewRequest):
    """Each member's load from `start` to `end` without and with a draft: a
    new commitment for `home_id`, or changes to `commitment_id`. Nothing is
    saved. Questions without a decision take their default (keep the
    variation; remove those past the end)."""
    check_range(body.start, body.end)
    viewer = Viewer(request.user)
    if body.commitment_id is not None:
        stored = viewer.commitment(body.commitment_id, change=True)
        draft = Commitment(id=stored.id, home_id=stored.home_id, name=stored.name, status=body.status)
    else:
        home = viewer.home_to_add_to(body.home_id)
        stored = None
        draft = Commitment(home_id=home.id, name="", status=body.status)
    plans, _ = plan_parts(stored, body.parts, body.decisions, today_for(request.user))
    source = draft_source(draft, plans)

    member_ids = Home.objects.get(id=draft.home_id).memberships.values_list("user_id", flat=True)
    people = [viewer.people[i] for i in member_ids if i in viewer.people]
    before = load_for(viewer, people, body.start, body.end)
    after = load_for(viewer, people, body.start, body.end, draft=source)
    return {
        "start": after.start,
        "end": after.end,
        "people": [
            {
                "user_id": b.person.user.id,
                "detail": b.person.detail,
                "before": days_out(b.days),
                "after": days_out(a.days),
                "weeks_before": b.weeks,
                "weeks_after": a.weeks,
            }
            for b, a in zip(before.people, after.people)
        ],
        "bars": bars_out([p for p in after.placed if p.commitment is draft]),
        "plans": plans_out(plans),
    }


REVIEWED = [MilestoneReview.ON_TRACK, MilestoneReview.NEEDS_CHANGE]


@capacity_v1_router.get("milestones", response={200: list[MilestoneSchema]})
def list_milestones(
    request: HttpRequest, person: Optional[int] = None, due_before: Optional[date] = None
):
    """Milestones to review, soonest first: those not yet reviewed that are
    overdue, then all those due from today to `due_before` (by default, two
    weeks ahead). For the commitments involving `person` (by default, you)
    that you can see in full."""
    viewer = Viewer(request.user)
    user_id = viewer.person(person).user.id if person is not None else request.user.id
    today = today_for(request.user)
    due_before = due_before or today + timedelta(days=14)
    milestones = (
        milestones_of(viewer, [user_id])
        .filter(due_date__lte=due_before)
        .exclude(due_date__lt=today, review__in=REVIEWED)
        .order_by("due_date", "id")[:200]
    )
    return milestones_out(milestones, viewer)


@capacity_v1_router.post("milestones/{milestone_id}/review", response={200: MilestoneSchema})
def review_milestone(request: HttpRequest, milestone_id: int, body: ReviewRequest):
    """Anyone who can change the commitment can review its milestones.
    `pending` takes a review back."""
    viewer = Viewer(request.user)
    milestone = milestones_of(viewer).filter(id=milestone_id).first()
    if milestone is None:
        raise HttpError(404, "Milestone not found")
    if not viewer.can_change(milestone.definition.commitment):
        raise HttpError(403, "You can't review this milestone")
    pending = body.review == MilestoneReview.PENDING
    milestone.review = body.review
    milestone.review_notes = "" if pending else body.notes
    milestone.reviewed_by = None if pending else request.user
    milestone.reviewed_at = None if pending else timezone.now()
    milestone.save()
    return milestones_out([milestone], viewer)[0]


@capacity_v1_router.get("totals", response={200: TotalsSchema})
def get_totals(
    request: HttpRequest,
    start: date,
    end: date,
    person: Optional[int] = None,
    group: Group = Group.MONTH,
    tag: Optional[str] = None,
):
    """Hours by tag and phase, per period, from `start` to `end` widened to
    whole periods, for `person` (by default, you) across all their homes.
    Only for people who share more than their load."""
    check_range(start, end)
    viewer = Viewer(request.user)
    target = in_full(viewer.person(person if person is not None else request.user.id))
    return totals_for(target.user, start, end, group, tag=tag)


@capacity_v1_router.get("tags", response={200: list[str]})
def list_tags(request: HttpRequest, person: Optional[int] = None):
    """The tags in the homes of `person` (by default, you), one spelling
    each. Only for people who share more than their load."""
    viewer = Viewer(request.user)
    target = in_full(viewer.person(person if person is not None else request.user.id))
    return tags_of(target.user)


@capacity_v1_router.get("free", response={200: FreeSchema})
def get_free(
    request: HttpRequest,
    start: date,
    end: date,
    people: list[int] = Query(...),
    mode: Mode = Mode.OVERLAP,
):
    """Shared free time per day and slot, from `start` to `end` widened to
    whole weeks: when all of `people` are free (`overlap`), or how much free
    time they have between them (`union`). From their load per slot only, so
    it works for anyone you can see and shows nothing of their commitments."""
    check_range(start, end)
    viewer = Viewer(request.user)
    persons = [viewer.person(user_id) for user_id in dict.fromkeys(people)]
    free = free_for(viewer, persons, start, end, mode)
    return {
        "start": free.start,
        "end": free.end,
        "mode": free.mode,
        "people": [p.user.id for p in persons],
        "days": [
            {
                "date": day,
                "normal": slot_values(f.normal),
                "free": slot_values(f.free),
                "maybe": slot_values(f.maybe),
                "count": slot_values(f.count),
            }
            for day, f in free.days.items()
        ],
        "weeks": free.weeks,
    }
