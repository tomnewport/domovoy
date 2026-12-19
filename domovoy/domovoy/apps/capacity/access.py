"""Who sees what of whose capacity, and who can change which commitments
(docs/CAPACITY.md, "Permissions and sharing"). Every capacity endpoint asks
a Viewer, so the rules live only here."""

from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from ninja.errors import HttpError

from domovoy.apps.capacity.models import Commitment
from domovoy.apps.dmv_home.models import SHARING_ORDER, CapacitySharing, Home, Membership


class Detail(str, Enum):
    FULL = "full"  # every commitment, in full
    LOAD = "load"  # how busy each slot is, and nothing else


@dataclass
class Person:
    """Someone whose capacity the viewer can see: the viewer, or a member of a
    home they share in which the planner is on."""

    user: object
    # What they share with the viewer: the highest level of their memberships
    # of the homes the two share. None for the viewer themselves.
    sharing: Optional[CapacitySharing]
    home_ids: list[int] = field(default_factory=list)  # the homes the two share

    @property
    def detail(self) -> Detail:
        if self.sharing in (None, CapacitySharing.READ, CapacitySharing.WRITE):
            return Detail.FULL
        return Detail.LOAD


class Viewer:
    """One person's view of the planner. Built per request: a few queries."""

    def __init__(self, user):
        self.user = user
        mine = list(Membership.objects.filter(user=user).select_related("home"))
        self.home_ids = {m.home_id for m in mine}
        self.edit_home_ids = {m.home_id for m in mine if m.can_edit}

        others = defaultdict(list)
        for m in (
            Membership.objects.filter(home_id__in=self.home_ids)
            .exclude(user=user)
            .select_related("user", "home")
        ):
            others[m.user_id].append(m)

        self.people = {user.id: Person(user=user, sharing=None, home_ids=sorted(self.home_ids))}
        for user_id, memberships in others.items():
            if not any(m.home.capacity_enabled for m in memberships):
                continue
            self.people[user_id] = Person(
                user=memberships[0].user,
                sharing=max(
                    (CapacitySharing(m.capacity_sharing) for m in memberships),
                    key=SHARING_ORDER.index,
                ),
                home_ids=sorted(m.home_id for m in memberships),
            )

        # Homes whose commitments the viewer sees in full: their own, and all
        # the homes of anyone sharing more than their load.
        full = [p.user.id for p in self.people.values() if p.detail == Detail.FULL]
        self.detail_home_ids = set(
            Membership.objects.filter(user_id__in=full).values_list("home_id", flat=True)
        )

        # Homes they can add to and change: those they can edit, and the
        # single-person homes of anyone sharing read-write with them.
        writers = [
            p.user.id for p in self.people.values() if p.sharing == CapacitySharing.WRITE
        ]
        members_by_home = defaultdict(list)
        for home_id, user_id in Membership.objects.filter(
            home__memberships__user_id__in=writers
        ).values_list("home_id", "user_id"):
            members_by_home[home_id].append(user_id)
        self.write_home_ids = self.edit_home_ids | {
            home_id
            for home_id, members in members_by_home.items()
            if len(set(members)) == 1 and members[0] in writers
        }

    def person(self, user_id: int) -> Person:
        """404 for anyone whose capacity the viewer can't see."""
        try:
            return self.people[user_id]
        except KeyError:
            raise HttpError(404, "Person not found")

    def can_see(self, commitment: Commitment) -> bool:
        return commitment.home_id in self.detail_home_ids

    def can_change(self, commitment: Commitment) -> bool:
        return commitment.home_id in self.write_home_ids

    def visible_commitments(self):
        return Commitment.objects.filter(home_id__in=self.detail_home_ids)

    def commitment(self, commitment_id: int, change=False) -> Commitment:
        """404 if the viewer can't see it; with `change`, 403 if they can't
        change it."""
        try:
            commitment = self.visible_commitments().select_related("home").get(id=commitment_id)
        except Commitment.DoesNotExist:
            raise HttpError(404, "Commitment not found")
        if change and not self.can_change(commitment):
            raise HttpError(403, "You can't change this commitment")
        return commitment

    def home_to_add_to(self, home_id: int) -> Home:
        """A home the viewer may add commitments to: one they can edit, or the
        single-person home of someone sharing read-write with them, with the
        planner on."""
        if home_id not in self.write_home_ids:
            if home_id in self.home_ids or home_id in self.detail_home_ids:
                raise HttpError(403, "You can't add commitments to this home")
            raise HttpError(404, "Home not found")
        home = Home.objects.get(id=home_id)
        if not home.capacity_enabled:
            raise HttpError(400, "The capacity planner is off in this home")
        return home
