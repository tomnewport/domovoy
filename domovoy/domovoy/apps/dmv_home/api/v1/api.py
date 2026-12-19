from django.db import transaction
from django.db.models import Manager
from django.http import HttpRequest
from django.utils import timezone
from ninja import Router
from domovoy.security.session_key import SessionHeader
from ninja.errors import HttpError
from domovoy.apps.dmv_home.access import NEEDS_EDIT, membership_in
from domovoy.apps.dmv_home.models import Home, HomeAccess, Membership, Holiday
from domovoy.apps.dmv_home.api.v1.schemas import (
    CreateHomeRequest,
    HomeSchema,
    MembershipSchema,
    UpdateHomeRequest,
    UpdateMembershipRequest,
    HolidaySchema,
    CreateHolidaySchema,
    UpdateHolidaySchema,
)

homes_v1_router = Router(tags=["Homes"], auth=[SessionHeader()])


def get_user_memberships(request: HttpRequest) -> Membership.objects.none():
    user = request.user
    if not user.is_authenticated:
        return (
            Membership.objects.none()
        )  # Return an empty queryset if not authenticated

    return user.memberships.prefetch_related("home", "user")


def check_name_is_free(request: HttpRequest, name: str, exclude_home_id=None):
    """Names are unique among one person's own homes only: another user's
    homes are never looked at, so this can't reveal their names."""
    clash = Home.objects.filter(memberships__user=request.user, name__iexact=name)
    if exclude_home_id is not None:
        clash = clash.exclude(id=exclude_home_id)
    if clash.exists():
        raise HttpError(409, "You already have a home with that name")


@homes_v1_router.post("homes")
def create_home(request: HttpRequest, data: CreateHomeRequest):
    memberships = get_user_memberships(request)
    if len(memberships) >= 5:
        raise HttpError(403, "Maximum number of memberships reached")
    check_name_is_free(request, data.name)

    # The home and its first membership are created together or not at all.
    with transaction.atomic():
        new_home = Home(name=data.name, description=data.description)
        new_home.save()
        new_membership = Membership(
            user=request.user,
            home=new_home,
            home_access=HomeAccess.EDIT,  # whoever creates a home runs it
        )
        new_membership.save()


@homes_v1_router.get("homes", response={200: list[HomeSchema]})
def list_homes(request: HttpRequest):
    memberships = get_user_memberships(request)
    homes = Home.objects.filter(memberships__in=memberships)
    return homes


@homes_v1_router.patch("homes/{home_id}")
def update_home(request: HttpRequest, home_id: str, body: UpdateHomeRequest):
    """Needs edit access."""
    memberships = get_user_memberships(request)
    try:
        home = Home.objects.get(memberships__in=memberships, id=home_id)
    except Home.DoesNotExist:
        raise HttpError(403, "Forbidden")
    if not memberships.get(home=home).can_edit:
        raise HttpError(403, NEEDS_EDIT)
    if body.name:
        check_name_is_free(request, body.name, exclude_home_id=home.id)
        home.name = body.name
    if body.description:
        home.description = body.description
    home.save()


@homes_v1_router.patch(
    "homes/{home_id}/members/{user_id}", response={200: MembershipSchema}
)
@transaction.atomic
def update_membership(
    request: HttpRequest, home_id: int, user_id: int, body: UpdateMembershipRequest
):
    """Change a member's access, job assignment or capacity sharing.

    Access and job assignment need edit access, and a home always keeps at
    least one member with edit access. Capacity sharing can only be changed
    by the member themselves. Turning job assignment off assigns their
    current jobs in the home to someone else."""
    mine = membership_in(request.user, home_id)
    # Locked, so two members can't each take the other's edit access at once.
    members = {m.user_id: m for m in Membership.objects.select_for_update().filter(home_id=home_id)}
    target = members.get(user_id)
    if target is None:
        raise HttpError(404, "Not a member of this home")

    if body.capacity_sharing is not None:
        if target.user_id != request.user.id:
            raise HttpError(403, "Only the member can change what they share")
        target.capacity_sharing = body.capacity_sharing

    if (body.home_access is not None or body.job_assignment is not None) and not mine.can_edit:
        raise HttpError(403, NEEDS_EDIT)
    if body.home_access is not None:
        others_can_edit = any(m.can_edit for m in members.values() if m.id != target.id)
        if body.home_access != HomeAccess.EDIT and not others_can_edit:
            raise HttpError(400, "A home needs at least one member with edit access")
        target.home_access = body.home_access
    stops_jobs = body.job_assignment is False and target.job_assignment
    if body.job_assignment is not None:
        target.job_assignment = body.job_assignment
    target.save()

    if stops_jobs:
        from domovoy.apps.regular_job.models import reassign_jobs_of  # avoids a cycle

        reassign_jobs_of(target.user, target.home)
    return target


@homes_v1_router.get("holidays", response={200: list[HolidaySchema]})
def list_upcoming_holidays(
    request: HttpRequest, include_past: bool = False
) -> Manager[Holiday]:
    """Your holidays, earliest first: those that haven't ended yet (a holiday
    runs to the end of its last day), or all of them with `include_past`."""
    memberships = get_user_memberships(request)
    holidays = Holiday.objects.filter(membership__in=memberships)
    if not include_past:
        holidays = holidays.filter(to_date__date__gte=timezone.now().date())
    return holidays.order_by("from_date")


@homes_v1_router.delete("holidays/{holiday_id}", response={200: None})
def delete_holiday(request: HttpRequest, holiday_id: str):
    try:
        holiday = Holiday.objects.get(membership__user=request.user, id=holiday_id)
    except Holiday.DoesNotExist:
        raise HttpError(404, "Not found")
    holiday.delete()


@homes_v1_router.patch("holidays/{holiday_id}", response={200: HolidaySchema})
def update_holiday(request: HttpRequest, holiday_id: str, data: UpdateHolidaySchema):
    try:
        holiday = Holiday.objects.get(membership__user=request.user, id=holiday_id)
    except Holiday.DoesNotExist:
        raise HttpError(404, "Not found")
    if data.from_date > data.to_date:
        raise HttpError(400, "From date must be before to date")
    if data.to_date.date() < timezone.now().date():
        raise HttpError(400, "Must end in the future")
    holiday.from_date = data.from_date
    holiday.to_date = data.to_date
    holiday.note = data.note
    holiday.save()
    return holiday


@homes_v1_router.post("holidays/", response={200: None})
def create_holiday(request: HttpRequest, data: CreateHolidaySchema):
    try:
        membership = Membership.objects.get(user=request.user, home__id=data.home_id)
    except Membership.DoesNotExist:
        raise HttpError(404, "Not found")
    if data.from_date > data.to_date:
        raise HttpError(400, "From date must be before to date")
    if data.to_date.date() < timezone.now().date():
        raise HttpError(400, "Must end in the future")

    Holiday(
        membership=membership,
        note=data.note,
        from_date=data.from_date,
        to_date=data.to_date,
    ).save()
