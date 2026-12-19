import copy
import datetime
from datetime import timedelta
from random import randrange, random
from typing import Optional

from django.db import models, transaction
from django.contrib.auth import get_user_model
from django.utils import timezone

from domovoy.apps.dmv_home.models import Home
from domovoy.apps.regular_job.cycle import cycle_days
from domovoy.apps.regular_job.rules import (
    Ruleset,
    generate_dates,
    RuleComputeResult,
    RuleComputeResultParticipant,
    CriticalityLevel,
    SnoozeOption,
)
from domovoy.apps.regular_job.utils import before_midnight

User = get_user_model()


class JobKind(models.TextChoices):
    # Repeats by its rules, and the assignment engine picks who and when.
    REGULAR = "regular", "Regular"
    # Done once, by anyone: its start date and deadline are set by hand,
    # never by the rules or the assignment engine. Once it has a completion
    # it's finished.
    ONE_OFF = "one_off", "One-off"


class RegularJobDefinition(models.Model):
    home = models.ForeignKey(
        to=Home, on_delete=models.CASCADE, related_name="regular_jobs"
    )
    kind = models.CharField(max_length=8, choices=JobKind.choices, default=JobKind.REGULAR)
    # One-off jobs only: another one-off job in the same home that has to be
    # done before this one can be.
    blocked_by = models.ForeignKey(
        to="self", on_delete=models.SET_NULL, null=True, blank=True, related_name="unblocks"
    )
    # A job taken out of use without deleting it (or its history): it isn't
    # listed or assigned, and isn't part of the upkeep ideal, until it's
    # reactivated.
    active = models.BooleanField(default=True)
    name = models.CharField(max_length=128)
    description = models.TextField(null=True, blank=True)
    value_max = models.PositiveSmallIntegerField()
    value_min = models.PositiveSmallIntegerField()
    value_default = models.PositiveSmallIntegerField()

    open_for_days = models.PositiveSmallIntegerField(default=0)
    criticality = models.CharField(
        max_length=1, choices=CriticalityLevel.choices, default=CriticalityLevel.LOW
    )
    rules = models.JSONField(default=dict)
    # The usual gap in days between the dates the rules schedule, while the
    # job is in season (see cycle.py); null without rules. Kept up to date by
    # save() whenever the rules change.
    cycle_days = models.FloatField(null=True, blank=True)
    assignment_notes = models.JSONField(null=True, blank=True)

    next_assigned_to = models.ForeignKey(
        to=User, on_delete=models.SET_NULL, default=None, blank=True, null=True
    )
    next_assigned_date = models.DateTimeField(blank=True, null=True)
    next_assigned_start_date = models.DateTimeField(blank=True, null=True)
    next_assigned_due_date = models.DateTimeField(blank=True, null=True)

    @classmethod
    def from_db(cls, db, field_names, values):
        job = super().from_db(db, field_names, values)
        # The rules as loaded, so save() can tell whether they've changed.
        if "rules" in job.__dict__:
            job._saved_rules = copy.deepcopy(job.rules)
        return job

    def save(self, *args, **kwargs):
        # A new job, or rules that have changed by any route (the API, the
        # admin): work out the cycle again. Unchanged rules (claims,
        # snoozes) skip the simulation.
        if not hasattr(self, "_saved_rules") or self._saved_rules != self.rules:
            self.cycle_days = cycle_days(Ruleset.model_validate(self.rules or {}))
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "cycle_days"}
        super().save(*args, **kwargs)
        self._saved_rules = copy.deepcopy(self.rules)

    @property
    def is_one_off(self) -> bool:
        return self.kind == JobKind.ONE_OFF

    @property
    def is_finished(self) -> bool:
        """A one-off job that has been done. (A regular job never finishes.)"""
        return self.is_one_off and self.instances.exists()

    @property
    def waiting_for(self) -> Optional["RegularJobDefinition"]:
        """The one-off job that has to be done before this one can be, if it
        hasn't been done yet."""
        if self.blocked_by_id is None:
            return None
        prerequisite = self.blocked_by
        # A deactivated prerequisite won't be done, so nothing waits for it.
        return None if prerequisite.is_finished or not prerequisite.active else prerequisite

    def deactivate(self):
        """Take the job out of use, keeping its history. A regular job's
        current assignment is dropped; a one-off keeps its dates."""
        self.active = False
        if not self.is_one_off:
            self.next_assigned_to = None
            self.next_assigned_date = None
            self.next_assigned_start_date = None
            self.next_assigned_due_date = None
            self.assignment_notes = None
        self.save()

    def reactivate(self):
        """Back in use: a regular job is assigned afresh from today."""
        self.active = True
        self.save()
        self.adjust()

    def snooze_options(self) -> list[SnoozeOption]:
        if not self.next_assigned_due_date:
            return []
        # Each skip is the next ideal date after the previous one, starting
        # from the current due date.
        skips = [self.assign(override_date=self.next_assigned_due_date.date())]
        if skips[0] is None:  # no rules, so no schedule to skip along
            return []
        for _ in range(6):
            skips.append(self.assign(override_date=skips[-1].ideal_date))

        today = timezone.now().date()

        options = [
            SnoozeOption(date=v.ideal_date, label=f"Skip +{i+1}")
            for i, v in enumerate(skips)
        ]
        options.append(SnoozeOption(date=today + timedelta(days=1), label="Tomorrow"))
        options.append(SnoozeOption(date=today + timedelta(days=2), label="+2 days"))
        options.append(SnoozeOption(date=today + timedelta(days=7), label="+1 week"))

        dates = set()

        filtered = [_ for _ in options if _.date > today and _.date > self.next_assigned_due_date.date()]
        unique = []
        for _ in filtered:
            if _.date not in dates:
                unique.append(_)
            dates.add(_.date)

        return sorted(unique, key=lambda _: _.date)

    def assign(self, preserve_member = False, override_date: Optional[datetime.date] = None):
        """Pick who does the job next, and when. Doesn't save anything.

        The ideal date is the first date the rules allow, counting from
        `override_date` (default: today).

        Each member rolls d6 dice: one per `home.d6_cost` points of score, at
        least `home.d6_min` and at most `home.d6_max`. The lowest total ranks
        first (a random tiebreak settles ties). With `preserve_member`, the
        current assignee "rolls" a single 0 and so ranks first. A member's
        first available date is the first date the rules allow that isn't in
        one of their holidays.

        Criticality decides what happens when holidays get in the way:
          L (low)    The top-ranked member, on their first available date, even
                     if that's after the ideal date.
          M (medium) The top-ranked member who is free on the ideal date, or
                     else whoever is free soonest.
          H (high)   The top-ranked member who is free on the ideal date, or
                     else the latest date between the baseline and the ideal
                     date when anyone is free (the rules' minimum gap doesn't
                     apply), or else the top-ranked member's first available
                     date.

        Only members with `job_assignment` take part.

        Returns None if there are no rules, no date within the search horizon
        satisfies them, or no member takes part in job assignment.
        """
        solution = RuleComputeResult()
        rules = Ruleset.model_validate(self.rules)
        baseline = override_date or timezone.now().date()
        if not len(rules.rules):
            return None
        solution.ideal_date = next(rules.find(baseline), None)
        if solution.ideal_date is None:  # the rules never match
            return None
        # Users and holidays in two queries, whatever the number of members.
        all_members = list(
            self.home.memberships.filter(job_assignment=True)
            .select_related("user")
            .prefetch_related("holiday_set")
        )
        if not all_members:  # nobody to assign
            return None
        for assignee in all_members:
            n_dice = max(
                min(assignee.score // self.home.d6_cost, self.home.d6_max),
                self.home.d6_min,
            )
            rolls = [randrange(1, 7) for _ in range(n_dice)]
            if preserve_member and assignee.user_id == self.next_assigned_to_id:
                # Rolls 0 to keep same assignee
                rolls = [0]
            tiebreak = random()
            calculator = rules.find(baseline)
            assignee_date = next(assignee.filter_available_dates(calculator))
            solution.participants.append(
                RuleComputeResultParticipant(
                    user_id=assignee.user.id,
                    user_name=assignee.user.name_full,
                    score=assignee.score,
                    rolls=rolls,
                    tiebreak=tiebreak,
                    first_available=assignee_date,
                )
            )

        solution.participants = sorted(
            solution.participants, key=lambda _: sum(_.rolls) + _.tiebreak
        )

        for participant in solution.participants:
            if (
                participant.first_available == solution.ideal_date
                or self.criticality == CriticalityLevel.LOW
            ):
                solution.assignee = participant.user_id
                solution.selected_date = participant.first_available
                solution.remark = (
                    "Perfect"
                    if participant.first_available == solution.ideal_date
                    else "Job can be delayed"
                )
                return solution

        if self.criticality == CriticalityLevel.MEDIUM:
            selected = min(solution.participants, key=lambda _: _.first_available)
            solution.assignee = selected.user_id
            solution.selected_date = selected.first_available
            solution.remark = (
                "Switched due to availability"
                if solution.selected_date == solution.ideal_date
                else "Closest available"
            )
            return solution

        # High-criticality follows Price is Right rules - as close to the date without going over
        best_solution = None
        for assignee in all_members:
            all_dates = generate_dates(baseline)
            for candidate_date in assignee.filter_available_dates(all_dates):
                if candidate_date > solution.ideal_date:
                    break
                if best_solution is None or best_solution[0] < candidate_date:
                    best_solution = (candidate_date, assignee)

        if best_solution is None:
            solution.assignee = solution.participants[0].user_id
            solution.selected_date = solution.participants[0].first_available
            solution.remark = "Failed to find a good date"
            return solution
        else:
            solution.assignee = best_solution[1].user_id
            solution.selected_date = best_solution[0]
            solution.remark = "Scheduled before holiday"
            return solution

    def validate_value(self, value: Optional[int] = None):
        """The claimed value (the default if None), clamped to the job's range."""
        with_default = self.value_default if value is None else value
        if with_default > self.value_max:
            return self.value_max
        if with_default < self.value_min:
            return self.value_min
        return with_default

    def claim(self, user: User, value: Optional[int] = None):
        # The job's own points, whoever does it and however late: a bonus for
        # picking up a late job would raise the helper's score, so the person
        # behind is given even more jobs and falls further behind.
        with transaction.atomic():
            # First off - increment the user's score. Also find the min score
            total_value = self.validate_value(value)
            all_memberships = self.home.memberships.all()
            for membership in all_memberships:
                if membership.user == user:
                    membership.score += total_value
            # The lowest score among the members who are assigned jobs (or,
            # if nobody is, among everyone). Someone left out of assignment
            # may never score, and would otherwise hold this at 0 for ever,
            # so scores would grow until everyone rolled the most dice.
            # 0 for a home with no members, so nothing is carried over.
            in_lottery = [m for m in all_memberships if m.job_assignment] or all_memberships
            min_score = min((m.score for m in in_lottery), default=0)

            # Now normalise - making that lowest score 0. A member left out of
            # assignment can be below it; they stop at 0.
            for membership in all_memberships:
                membership.score = max(membership.score - min_score, 0)
                membership.save()

            self.home.base_score += min_score
            self.home.save()
            
            # Create instance
            instance = RegularJobInstance(
                job=self,
                value=total_value,
                completed_by=user,
                assigned_at=self.next_assigned_date,
                can_start_at=self.next_assigned_start_date,
                due_at=self.next_assigned_due_date,
                completed_at=timezone.now(),
            )
            instance.save()

            # Cancel next assignment
            self.next_assigned_to = None
            self.next_assigned_date = None
            self.next_assigned_start_date = None
            self.next_assigned_due_date = None
            self.assignment_notes = None
            self.save()

        solution = self.assign()
        if solution:
            self.next_assigned_to = User.objects.get(id=solution.assignee)
            self.next_assigned_date = timezone.now()
            self.next_assigned_due_date = before_midnight(
                solution.selected_date
            )
            self.next_assigned_start_date = max(
                self.next_assigned_date + timedelta(hours=1),
                self.next_assigned_due_date - timedelta(days=self.open_for_days)
            )
            self.assignment_notes = solution.model_dump(mode="json")
            self.save()
        return total_value

    def adjust(self):
        if self.is_one_off:
            # Its dates are set by hand; with no rules, assign() would clear them.
            return
        if not self.active:  # not assigned while deactivated
            return
        if self.next_assigned_date:
            override_date = self.next_assigned_date.date()
        else:
            override_date = None
        solution = self.assign(preserve_member=True, override_date=override_date)
        if solution:
            self.next_assigned_to = User.objects.get(id=solution.assignee)
            self.next_assigned_date = timezone.now()
            self.next_assigned_due_date = before_midnight(
                solution.selected_date
            )
            self.next_assigned_start_date = max(
                self.next_assigned_date + timedelta(hours=1),
                self.next_assigned_due_date - timedelta(days=self.open_for_days)
            )
            self.assignment_notes = solution.model_dump(mode="json")
        else:
            self.next_assigned_to = None
            self.next_assigned_due_date = None
            self.next_assigned_date = None
            self.next_assigned_start_date = None
            self.assignment_notes = None
        self.save()


def reassign_jobs_of(user, home) -> None:
    """Assign afresh the home's regular jobs currently assigned to `user`,
    once they no longer take part in job assignment (or have left)."""
    jobs = RegularJobDefinition.objects.filter(
        home=home, next_assigned_to=user, kind=JobKind.REGULAR, active=True
    )
    for job in jobs:
        job.adjust()


class RegularJobInstance(models.Model):
    job = models.ForeignKey(
        to=RegularJobDefinition, on_delete=models.CASCADE, related_name="instances"
    )
    # Points awarded. (Overdue bonuses were removed in 0004, which took
    # them back out of past completions.)
    value = models.PositiveSmallIntegerField()
    completed_by = models.ForeignKey(
        to=User, on_delete=models.PROTECT, related_name="regular_jobs"
    )

    assigned_at = models.DateTimeField(blank=True, null=True)
    can_start_at = models.DateTimeField(blank=True, null=True)
    due_at = models.DateTimeField(blank=True, null=True)
    completed_at = models.DateTimeField(blank=True, null=True)
