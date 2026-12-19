"""The capacity planner (docs/CAPACITY.md). What each person sees is decided
by `capacity.access.Viewer`."""

from datetime import date
from typing import Optional

from django.db import transaction
from django.db.models import Prefetch
from django.http import HttpRequest
from ninja import Query, Router
from ninja.errors import HttpError

from domovoy.apps.capacity.access import Viewer
from domovoy.apps.capacity.api.v1.schemas import (
    CommitmentSchema,
    CreateCommitmentRequest,
    LoadSchema,
    PartRequest,
    PersonSchema,
    UpdateCommitmentRequest,
)
from domovoy.apps.capacity.load import MAX_RANGE_DAYS, load_for
from domovoy.apps.capacity.models import Commitment, Part, Tag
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


@capacity_v1_router.get("load", response={200: LoadSchema})
def get_load(
    request: HttpRequest, start: date, end: date, people: Optional[list[int]] = Query(None)
):
    """Load per day and slot, and weekly utilisation, for `people` (by
    default, you) from `start` to `end`, widened to whole weeks.

    Totals always count every home a person belongs to. Commitments and their
    bars are included only where you may see them in full."""
    if end < start:
        raise HttpError(400, "The range ends before it starts")
    if (end - start).days > MAX_RANGE_DAYS:
        raise HttpError(400, "The range is too long")
    viewer = Viewer(request.user)
    persons = [viewer.person(user_id) for user_id in dict.fromkeys(people or [request.user.id])]
    report = load_for(viewer, persons, start, end)
    return {
        "start": report.start,
        "end": report.end,
        "people": [
            {
                "user_id": p.person.user.id,
                "detail": p.person.detail,
                "normal_capacity": p.normal.root,
                "days": [
                    {
                        "date": day,
                        "confirmed": slot_values(load.confirmed),
                        "tentative": slot_values(load.tentative),
                    }
                    for day, load in p.days.items()
                ],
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
            }
            for c in report.commitments
        ],
        "bars": [
            {
                "commitment_id": p.commitment.id,
                "part_id": p.occurrence.part_id,
                "occurrence_index": p.occurrence.index,
                "phase": p.span.phase,
                "first": p.span.first,
                "last": p.span.last,
            }
            for p in report.placed
        ],
    }


def with_details(commitments):
    return commitments.select_related("home", "created_by", "updated_by").prefetch_related(
        "tags", Prefetch("parts", queryset=Part.objects.prefetch_related("occurrences"))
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


def save_parts(commitment: Commitment, parts: list[PartRequest]):
    """Make the commitment's parts these: change those with an id, add those
    without, and delete the rest."""
    existing = {p.id: p for p in commitment.parts.all()}
    keep = set()
    for given in parts:
        if given.id is None:
            part = Part(commitment=commitment)
        elif given.id in existing:
            part = existing[given.id]
        else:
            raise HttpError(400, f"Part {given.id} is not part of this commitment")
        part.name = given.name
        part.start_date = given.start_date
        part.main = given.main.model_dump(mode="json")
        part.preparation = given.preparation.model_dump(mode="json") if given.preparation else None
        part.wrap_up = given.wrap_up.model_dump(mode="json") if given.wrap_up else None
        part.repeat = given.repeat.model_dump(mode="json") if given.repeat else None
        part.save()
        part.sync_occurrences()
        keep.add(part.id)
    commitment.parts.exclude(id__in=keep).delete()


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
    save_parts(commitment, body.parts)
    return reloaded(commitment.id, viewer)


@capacity_v1_router.patch("commitments/{commitment_id}", response={200: CommitmentSchema})
@transaction.atomic
def update_commitment(request: HttpRequest, commitment_id: int, body: UpdateCommitmentRequest):
    viewer = Viewer(request.user)
    commitment = viewer.commitment(commitment_id, change=True)
    for name in ("name", "description", "status"):
        if (value := getattr(body, name)) is not None:
            setattr(commitment, name, value)
    commitment.updated_by = request.user
    commitment.save()
    if body.tags is not None:
        set_tags(commitment, body.tags)
    if body.parts is not None:
        save_parts(commitment, body.parts)
    return reloaded(commitment.id, viewer)


@capacity_v1_router.delete("commitments/{commitment_id}", response={200: None})
def delete_commitment(request: HttpRequest, commitment_id: int):
    Viewer(request.user).commitment(commitment_id, change=True).delete()
