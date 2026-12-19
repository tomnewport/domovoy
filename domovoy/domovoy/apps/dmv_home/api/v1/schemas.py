from datetime import datetime
from typing import Optional

from ninja import Schema, ModelSchema
from pydantic import Field, constr

from domovoy.apps.dmv_home.models import (
    CapacitySharing,
    Home,
    HomeAccess,
    HomeInvite,
    Membership,
    Holiday,
)

from domovoy.apps.dmv_user.api.v1.schemas import UserSchema


class CreateHomeRequest(Schema):
    name: constr(min_length=3, max_length=100)
    description: constr(max_length=1000)


class UpdateHomeRequest(Schema):
    name: Optional[constr(min_length=3, max_length=100)] = None
    description: Optional[constr(max_length=1000)] = None
    capacity_enabled: Optional[bool] = None


class MembershipSchema(ModelSchema):
    user: UserSchema

    class Meta:
        model = Membership
        fields = ["score", "home_access", "job_assignment", "capacity_sharing"]


class UpdateMembershipRequest(Schema):
    home_access: Optional[HomeAccess] = None
    job_assignment: Optional[bool] = None
    capacity_sharing: Optional[CapacitySharing] = None


class HomeSchema(ModelSchema):
    memberships: list[MembershipSchema]

    class Meta:
        model = Home
        fields = ["id", "name", "description", "capacity_enabled"]


class HomeOnlySchema(ModelSchema):
    class Meta:
        model = Home
        fields = ["id", "name", "description", "capacity_enabled"]


class MembershipWithHomeSchema(MembershipSchema):
    home: HomeOnlySchema


class HolidaySchema(ModelSchema):
    membership: MembershipWithHomeSchema

    class Meta:
        model = Holiday
        fields = ["id", "note", "from_date", "to_date"]  # membership: declared above


class UpdateHolidaySchema(Schema):
    from_date: datetime
    to_date: datetime
    note: constr(max_length=256)


class CreateHolidaySchema(Schema):
    home_id: int
    from_date: datetime
    to_date: datetime
    note: constr(max_length=256)


class CreateInviteRequest(Schema):
    """The settings the new member's membership will have. They can choose to
    share less than `capacity_sharing`, never more."""

    home_access: HomeAccess = HomeAccess.VIEW
    job_assignment: bool = True
    capacity_sharing: CapacitySharing = CapacitySharing.LOAD
    days_valid: int = Field(7, ge=1, le=30)


class InviteSchema(ModelSchema):
    class Meta:
        model = HomeInvite
        fields = [
            "id",
            "home_access",
            "job_assignment",
            "capacity_sharing",
            "created_at",
            "expires_at",
        ]


class CreatedInviteSchema(InviteSchema):
    # Only ever returned here: the server keeps a hash of it.
    token: str


class InvitePreviewSchema(Schema):
    home_id: int
    home_name: str
    invited_by: str
    home_access: HomeAccess
    job_assignment: bool
    capacity_sharing: CapacitySharing
    expires_at: datetime
    already_member: bool


class AcceptInviteRequest(Schema):
    capacity_sharing: CapacitySharing
