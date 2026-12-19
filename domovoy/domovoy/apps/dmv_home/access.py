"""Who can do what in a home, for every app's API."""

from ninja.errors import HttpError

from domovoy.apps.dmv_home.models import Membership

NEEDS_EDIT = "You need edit access to this home"


def membership_in(user, home_id) -> Membership:
    """The user's membership of the home; 404 if they aren't a member."""
    try:
        return Membership.objects.select_related("home").get(user=user, home_id=home_id)
    except Membership.DoesNotExist:
        raise HttpError(404, "Home not found")


def require_edit(user, home_id) -> Membership:
    """The user's membership of the home, if it has edit access: 404 if they
    aren't a member, 403 if they can only view it."""
    membership = membership_in(user, home_id)
    if not membership.can_edit:
        raise HttpError(403, NEEDS_EDIT)
    return membership
