import hashlib
import secrets

from django.db import models
from django.contrib.auth import get_user_model
from django.utils import timezone


User = get_user_model()


class Home(models.Model):
    # Not unique: two households can both have a "Home". The API keeps names
    # unique among one person's own homes, where they appear side by side.
    name = models.CharField(max_length=128)
    description = models.TextField(blank=True, null=True)
    members = models.ManyToManyField(to=User, through="Membership")

    base_score = models.PositiveIntegerField(default=0)

    d6_cost = models.PositiveSmallIntegerField(default=60)
    d6_min = models.PositiveSmallIntegerField(default=1)
    d6_max = models.PositiveSmallIntegerField(default=6)

    # The capacity planner (docs/CAPACITY.md): whether the home's members see
    # each other's capacity, and can add commitments to it. Commitments that
    # exist count towards members' load either way.
    capacity_enabled = models.BooleanField(default=False)

    def __str__(self):
        return self.name


class HomeAccess(models.TextChoices):
    """What a member can change in their home."""

    VIEW = "view", "View"  # see the home and its jobs; do and snooze their own jobs
    EDIT = "edit", "Edit"  # also the home's settings, its jobs and its members


class CapacitySharing(models.TextChoices):
    """What the home's other members see of this member's capacity, from
    their commitments in all their homes. Only the member can change it."""

    LOAD = "load", "Load only"  # how busy each slot is, as a percentage; no details
    READ = "read", "Read-only"  # every commitment, in full
    WRITE = "write", "Read-write"  # and edit those in the member's single-person homes


class Membership(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="memberships")
    home = models.ForeignKey(Home, on_delete=models.CASCADE, related_name="memberships")
    score = models.PositiveIntegerField(default=0)

    home_access = models.CharField(
        max_length=8, choices=HomeAccess.choices, default=HomeAccess.VIEW
    )
    # False: never picked by RegularJobDefinition.assign(), though they can
    # still do jobs.
    job_assignment = models.BooleanField(default=True)
    capacity_sharing = models.CharField(
        max_length=8, choices=CapacitySharing.choices, default=CapacitySharing.LOAD
    )

    def __str__(self):
        return f"{self.user} in {self.home}"

    @property
    def can_edit(self) -> bool:
        return self.home_access == HomeAccess.EDIT

    def filter_available_dates(self, candidate_dates):
        """Yield the candidate dates that don't fall in one of this member's holidays.

        Reads `holiday_set.all()`, so prefetching `holiday_set` saves a query.
        """
        holidays = [(h.from_date.date(), h.to_date.date()) for h in self.holiday_set.all()]
        for candidate in candidate_dates:
            if not any(first <= candidate <= last for first, last in holidays):
                yield candidate


class HomeInvite(models.Model):
    """A link that lets someone join a home, with the settings their
    membership will have. It works once, until it expires or is revoked.

    Only a hash of the token is stored; the link itself is shown once, to
    whoever made it. Tokens are long and random, so a plain SHA-256 can be
    looked up directly (unlike a password, which needs a slow salted hash).
    """

    home = models.ForeignKey(Home, on_delete=models.CASCADE, related_name="invites")
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")
    token_hash = models.CharField(max_length=64, unique=True)

    home_access = models.CharField(
        max_length=8, choices=HomeAccess.choices, default=HomeAccess.VIEW
    )
    job_assignment = models.BooleanField(default=True)
    # The most the new member is asked to share; they can choose less.
    capacity_sharing = models.CharField(
        max_length=8, choices=CapacitySharing.choices, default=CapacitySharing.LOAD
    )

    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Invite to {self.home}"

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    @classmethod
    def issue(cls, **fields) -> tuple["HomeInvite", str]:
        """A new, saved invite and its token (which isn't stored)."""
        token = secrets.token_urlsafe(32)
        invite = cls.objects.create(token_hash=cls.hash_token(token), **fields)
        return invite, token

    @property
    def is_open(self) -> bool:
        return (
            self.used_at is None and self.revoked_at is None and self.expires_at > timezone.now()
        )


# The order of the sharing levels, least first: a new member can share less
# than an invite asks, never more.
SHARING_ORDER = [CapacitySharing.LOAD, CapacitySharing.READ, CapacitySharing.WRITE]


class Holiday(models.Model):
    membership = models.ForeignKey(to=Membership, on_delete=models.CASCADE)
    note = models.CharField(max_length=256)
    from_date = models.DateTimeField()
    to_date = models.DateTimeField()
