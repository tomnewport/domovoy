from typing import Optional, Union, Literal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, Exists, Min, OuterRef, Q
from django.http import HttpRequest
from ninja import Query, Router
from datetime import date, datetime, timedelta
from django.utils import timezone

from domovoy.apps.regular_job.cycle import PACE_DAYS, pace
from domovoy.apps.regular_job.rules import Ruleset, SnoozeOption
from domovoy.apps.regular_job.utils import before_midnight, local_date, start_of_day
from domovoy.security.session_key import SessionHeader
from ninja.errors import HttpError
from domovoy.apps.regular_job.api.v1.schemas import (
    RegularJobDefinitionSchema,
    CreateRegularJobDefinitionRequest,
    CreateRegularJobInstanceRequest, RegularJobDefinitionEditSchema, RegularJobInstanceSchema, ClaimResponse,
    JobCompletionSchema,
    JobPaceSchema,
    OneOffJobRequest,
)
from domovoy.apps.dmv_home.access import membership_in, require_edit
from domovoy.apps.dmv_home.models import Home
from domovoy.apps.regular_job.models import JobKind, RegularJobDefinition, RegularJobInstance

from domovoy.apps.regular_job.stats import HomeStatistics, get_statistics
from domovoy.apps.regular_job.upkeep import HomeUpkeep, get_upkeep

regular_jobs_v1_router = Router(tags=["Regular Jobs"], auth=[SessionHeader()])

User = get_user_model()


@regular_jobs_v1_router.get(
    "/definitions", response={200: list[RegularJobDefinitionSchema]}
)
def list_all_regular_job_definition(
    request: HttpRequest,
    home_id: Optional[int] = None,
    assignee: Union[Literal["*"], int, None] = None,
    include_inactive: bool = False,
):
    """Your homes' jobs. One-off jobs that have been done are left out, and
    deactivated jobs unless `include_inactive`."""
    user_homes = request.user.home_set.all()
    shortlist = (
        RegularJobDefinition.objects.filter(home__in=user_homes)
        .annotate(done=Exists(RegularJobInstance.objects.filter(job=OuterRef("pk"))))
        .exclude(Q(kind=JobKind.ONE_OFF) & Q(done=True))
    )
    if not include_inactive:
        shortlist = shortlist.filter(active=True)
    if home_id:
        shortlist = shortlist.filter(home__id=home_id)

    if assignee == "*":
        shortlist = shortlist.exclude(next_assigned_to=None)

    if isinstance(assignee, int):
        shortlist = shortlist.filter(next_assigned_to_id=assignee)

    return shortlist


@regular_jobs_v1_router.patch(
    "/definitions/{definition_id}", response={200: RegularJobDefinitionSchema}
)
def edit_regular_job_definition(
    request: HttpRequest,
    definition_id: int,
    changes: RegularJobDefinitionEditSchema
):
    user_homes = request.user.home_set.all()
    try:
        job = RegularJobDefinition.objects.get(home__in=user_homes, id=definition_id)
    except RegularJobDefinition.DoesNotExist:
        raise HttpError(404, "Not found")
    require_edit(request.user, job.home_id)
    if job.is_one_off:
        raise HttpError(400, "Edit a one-off job with PATCH /one_off_jobs/{id}")
    for k, v in changes.model_dump(exclude_none=True).items():
        setattr(job, k, v)
    job.save()
    if changes.rules:
        job.adjust()
    return job


@regular_jobs_v1_router.post("/definitions")
def create_regular_job_definition(
    request: HttpRequest, home_id: int, data: CreateRegularJobDefinitionRequest
):
    home = require_edit(request.user, home_id).home
    if home.regular_jobs.count() >= 500:
        raise HttpError(403, "Job definition limit exceeded")

    new_job = RegularJobDefinition(home=home, **data.model_dump())
    new_job.save()
    new_job.adjust()


def apply_one_off(job: RegularJobDefinition, data: OneOffJobRequest) -> None:
    """Set a one-off job's fields from the form. Doesn't save."""
    prerequisite = None
    if data.blocked_by is not None:
        try:
            prerequisite = RegularJobDefinition.objects.get(
                id=data.blocked_by, home=job.home, kind=JobKind.ONE_OFF, active=True
            )
        except RegularJobDefinition.DoesNotExist:
            raise HttpError(400, "It can only wait for another one-off job in the same home")
        # Waiting for a job that's done is pointless as a new link, but an
        # edit can keep the link it already had.
        if prerequisite.is_finished and prerequisite.id != job.blocked_by_id:
            raise HttpError(400, f"{prerequisite.name} has already been done")
        # Following the chain back from the prerequisite mustn't reach this job.
        link = prerequisite
        while link is not None:
            if job.pk is not None and link.pk == job.pk:
                raise HttpError(400, "Jobs can't wait for each other")
            link = link.blocked_by
    job.kind = JobKind.ONE_OFF
    job.name = data.name
    job.description = data.description
    job.value_min = job.value_max = job.value_default = data.value
    job.criticality = data.priority
    job.blocked_by = prerequisite
    job.rules = {}
    job.open_for_days = 0
    job.next_assigned_to = None  # anyone can do it
    job.next_assigned_start_date = start_of_day(data.start_date) if data.start_date else None
    job.next_assigned_due_date = before_midnight(data.due_date) if data.due_date else None


@regular_jobs_v1_router.post("/one_off_jobs", response={200: RegularJobDefinitionSchema})
def create_one_off_job(request: HttpRequest, home_id: int, data: OneOffJobRequest):
    """Set up a job to be done once, by anyone in the home: points (default
    60), priority (default medium), optional start date and deadline, and
    optionally another one-off job that has to be done first."""
    home = require_edit(request.user, home_id).home
    if home.regular_jobs.count() >= 500:
        raise HttpError(403, "Job definition limit exceeded")
    job = RegularJobDefinition(home=home)
    apply_one_off(job, data)
    # Names this (only) occurrence, so a repeated claim is refused.
    job.next_assigned_date = timezone.now()
    job.save()
    return job


@regular_jobs_v1_router.patch(
    "/one_off_jobs/{job_id}", response={200: RegularJobDefinitionSchema}
)
@transaction.atomic
def edit_one_off_job(request: HttpRequest, job_id: int, data: OneOffJobRequest):
    """Change a one-off job that hasn't been done yet (every field, as when
    it was set up)."""
    job = locked_definition(request, job_id)
    require_edit(request.user, job.home_id)
    if not job.is_one_off:
        raise HttpError(400, "Not a one-off job")
    if job.is_finished:
        raise HttpError(409, "This job has already been done")
    apply_one_off(job, data)
    job.save()
    return job


@regular_jobs_v1_router.get(
    "/definitions/{definition_id}/instances", response={200: list[RegularJobInstanceSchema]}
)
def list_instances(
    request: HttpRequest, definition_id: int
) -> HomeStatistics:
    user_homes = request.user.home_set.all()
    try:
        definition = RegularJobDefinition.objects.get(
            id=definition_id, home__in=user_homes
        )
    except RegularJobDefinition.DoesNotExist:
        raise HttpError(404, "Job definition not found")
    return definition.instances.all()


def same_occurrence(current: Optional[datetime], seen: Optional[datetime]) -> bool:
    """Whether the occurrence the client saw (its `next_assigned_date`) is still current."""
    # Each claim, snooze or reassignment sets a new timestamp. The API sends
    # it to the millisecond (Django's JSON encoder), so compare at that
    # precision: claims even a moment apart still differ.
    if current is None or seen is None:
        return current is seen
    return current.replace(microsecond=current.microsecond // 1000 * 1000) == seen.replace(
        microsecond=seen.microsecond // 1000 * 1000
    )


def locked_definition(request: HttpRequest, definition_id: int) -> RegularJobDefinition:
    """The job, row-locked for the rest of the transaction, if it's in your homes."""
    try:
        return RegularJobDefinition.objects.select_for_update().get(
            id=definition_id, home__in=request.user.home_set.all()
        )
    except RegularJobDefinition.DoesNotExist:
        raise HttpError(404, "Job definition not found")


ALREADY_DONE = "Already done: this job has moved on since you opened it."


@regular_jobs_v1_router.post(
    "/definitions/{definition_id}/instances", response={200: ClaimResponse}
)
@transaction.atomic
def create_instance(
    request: HttpRequest, definition_id: int, data: CreateRegularJobInstanceRequest
) -> ClaimResponse:
    # Locked, so two claims for the same occurrence can't both pass the check.
    definition = locked_definition(request, definition_id)
    if definition.is_finished:
        raise HttpError(409, ALREADY_DONE)
    if not definition.active:
        raise HttpError(400, "This job has been deactivated")
    if data.assigned_at is not None and not same_occurrence(
        definition.next_assigned_date, data.assigned_at
    ):
        raise HttpError(409, ALREADY_DONE)
    prerequisite = definition.waiting_for
    if prerequisite is not None:
        raise HttpError(400, f"This can't be done until {prerequisite.name} is done")

    value = definition.claim(request.user, data.value)

    return ClaimResponse(
        value=value,
        statistics=get_statistics(request.user, definition.home, 30),
        result=definition.assignment_notes,
        definition=definition,
    )


@regular_jobs_v1_router.get(
    "/definitions/{definition_id}/snooze", response={200: list[SnoozeOption]}
)
def get_snooze_options(request: HttpRequest, definition_id: int) -> HomeStatistics:
    user_homes = request.user.home_set.all()
    try:
        definition = RegularJobDefinition.objects.get(
            id=definition_id, home__in=user_homes
        )
    except RegularJobDefinition.DoesNotExist:
        raise HttpError(404, "Job definition not found")

    return definition.snooze_options()


@regular_jobs_v1_router.post(
    "/definitions/{definition_id}/snooze", response={200: RegularJobDefinitionSchema}
)
@transaction.atomic
def snooze(
    request: HttpRequest,
    definition_id: int,
    new_date: date,
    assigned_at: Optional[datetime] = None,
):
    """Move the current occurrence to `new_date`. With `assigned_at` (the
    job's `next_assigned_date` as you saw it), refused with 409 if that
    occurrence has since been dealt with, so a stale snooze can't move the
    next one instead.

    With view access, only a job assigned to you."""
    definition = locked_definition(request, definition_id)
    if (
        definition.next_assigned_to_id != request.user.id
        and not membership_in(request.user, definition.home_id).can_edit
    ):
        raise HttpError(403, "You can only snooze your own jobs")
    if definition.is_one_off:
        raise HttpError(400, "One-off jobs can't be snoozed; change the deadline instead")
    if not definition.active:
        raise HttpError(400, "This job has been deactivated")
    if assigned_at is not None and not same_occurrence(definition.next_assigned_date, assigned_at):
        raise HttpError(409, ALREADY_DONE)

    definition.next_assigned_date = timezone.now()
    definition.next_assigned_due_date = before_midnight(new_date)
    definition.next_assigned_start_date = definition.next_assigned_due_date - timedelta(
        days=definition.open_for_days
    )
    definition.save()
    return definition


@regular_jobs_v1_router.post(
    "/definitions/{definition_id}/deactivate", response={200: RegularJobDefinitionSchema}
)
@transaction.atomic
def deactivate(request: HttpRequest, definition_id: int):
    """Take a job out of use without deleting it: it's no longer listed (see
    `include_inactive`) or assigned, and leaves the upkeep ideal. Its
    completions, and the points they earned, stay. Needs edit access."""
    definition = locked_definition(request, definition_id)
    require_edit(request.user, definition.home_id)
    definition.deactivate()
    return definition


@regular_jobs_v1_router.post(
    "/definitions/{definition_id}/reactivate", response={200: RegularJobDefinitionSchema}
)
@transaction.atomic
def reactivate(request: HttpRequest, definition_id: int):
    """Put a deactivated job back in use; a regular job is assigned afresh.
    Needs edit access."""
    definition = locked_definition(request, definition_id)
    require_edit(request.user, definition.home_id)
    definition.reactivate()
    return definition


@regular_jobs_v1_router.get("/statistics", response={200: HomeStatistics})
def home_statistics(
    request: HttpRequest, home_id: int, days: int = Query(30, ge=1, le=365)
):
    """Each member's points per day over the last `days` days, for one of your homes."""
    try:
        home = request.user.home_set.get(id=home_id)
    except Home.DoesNotExist:
        raise HttpError(404, "Home not found")
    return get_statistics(request.user, home, days)


@regular_jobs_v1_router.get("/instances", response={200: list[JobCompletionSchema]})
def list_completions(
    request: HttpRequest,
    home_id: Optional[int] = None,
    user_id: Optional[int] = None,
    since: Optional[datetime] = None,
    before: Optional[datetime] = None,
    limit: int = Query(30, ge=1, le=100),
):
    """Jobs completed in your homes, newest first.

    Narrow it to one home (`home_id`) or one member (`user_id`), to completions
    from `since` onwards, and page back with `before` (the `completed_at` of
    the last item you have).
    """
    completions = RegularJobInstance.objects.filter(
        job__home__in=request.user.home_set.all(), completed_at__isnull=False
    ).select_related("job")
    if home_id is not None:
        completions = completions.filter(job__home_id=home_id)
    if user_id is not None:
        completions = completions.filter(completed_by_id=user_id)
    if since is not None:
        completions = completions.filter(completed_at__gte=since)
    if before is not None:
        completions = completions.filter(completed_at__lt=before)
    return [
        JobCompletionSchema(
            id=completion.id,
            job_id=completion.job_id,
            job_name=completion.job.name,
            home_id=completion.job.home_id,
            value=completion.value,
            completed_by_id=completion.completed_by_id,
            completed_at=completion.completed_at,
            due_at=completion.due_at,
            on_time=None if completion.due_at is None else completion.completed_at <= completion.due_at,
        )
        for completion in completions.order_by("-completed_at", "-id")[:limit]
    ]


@regular_jobs_v1_router.get("/pace", response={200: list[JobPaceSchema]})
def job_pace(request: HttpRequest, home_id: int):
    """How often each of a home's active regular jobs has been done.

    `done_30`, `done_90`, `done_365`: times done in the last 30, 90 and 365
    days; `done_all`: ever. Then, over the last year (or four of its cycles,
    if longer; or since it was first done), against how often its rules
    scheduled it: the schedule is simulated over the same period, so a
    seasonal job is only expected in season. `ratio` is scheduled / done: 1
    on schedule, 2 done half as often, 0.5 twice as often, null if not done
    at all. `since`, `intended`, `done` and `ratio` are null for a job
    without rules or never done.
    """
    try:
        home = request.user.home_set.get(id=home_id)
    except Home.DoesNotExist:
        raise HttpError(404, "Home not found")
    jobs = {
        job.id: job
        for job in RegularJobDefinition.objects.filter(home=home, kind=JobKind.REGULAR, active=True)
    }
    now = timezone.now()
    today = local_date(now)
    totals = {
        row["job_id"]: row
        for row in RegularJobInstance.objects.filter(job_id__in=jobs, completed_at__isnull=False)
        .values("job_id")
        .annotate(
            first=Min("completed_at"),
            done_all=Count("id"),
            # Whole days in the home's time, today included: the same days the
            # comparison with the schedule counts.
            **{
                f"done_{days}": Count(
                    "id",
                    filter=Q(completed_at__gte=start_of_day(today - timedelta(days=days - 1))),
                )
                for days in (30, 90, 365)
            },
        )
        .order_by()
    }
    first_done = {job_id: row["first"] for job_id, row in totals.items()}
    # Each job's period: back a year (or four cycles), or to when it was first done.
    since = {
        job_id: max(
            today - timedelta(days=max(PACE_DAYS, round(4 * (job.cycle_days or 0)))),
            local_date(first_done[job_id]),
        )
        for job_id, job in jobs.items()
        if job_id in first_done
    }
    done: dict[int, list[date]] = {job_id: [] for job_id in since}
    earliest = min(since.values(), default=today)
    for job_id, completed_at in RegularJobInstance.objects.filter(
        job_id__in=since, completed_at__gte=start_of_day(earliest)
    ).values_list("job_id", "completed_at"):
        done[job_id].append(local_date(completed_at))
    paces = []
    for job_id in jobs:
        counts = {
            f"done_{period}": totals.get(job_id, {}).get(f"done_{period}", 0)
            for period in (30, 90, 365, "all")
        }
        result = (
            pace(Ruleset.model_validate(jobs[job_id].rules or {}), done[job_id], since[job_id], today)
            if job_id in since
            else None
        )
        paces.append(
            JobPaceSchema(
                job_id=job_id,
                **counts,
                **(result or {"since": None, "intended": None, "done": None, "ratio": None}),
            )
        )
    return paces


@regular_jobs_v1_router.get("/upkeep", response={200: HomeUpkeep})
def home_upkeep(request: HttpRequest, home_id: int, days: int = Query(56, ge=7, le=365)):
    """How well one of your homes is keeping up with its jobs.

    `ideal_per_week`: the points a week of every job done on schedule would
    earn (each job's occurrences per week, from its rules over a year, times
    its default value). `daily_points`: points actually earned each day of
    the last `days`. `daily_jobs`, `daily_on_time`
    and `daily_late`: jobs completed each day, and how many of those met or
    missed a due date. `jobs`: each job's share of the ideal.
    """
    try:
        home = request.user.home_set.get(id=home_id)
    except Home.DoesNotExist:
        raise HttpError(404, "Home not found")
    return get_upkeep(home, days)
