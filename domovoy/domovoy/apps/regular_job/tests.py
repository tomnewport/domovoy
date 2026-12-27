from datetime import date, datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase
from django.utils import timezone

from pydantic import ValidationError

from domovoy.apps.dmv_home.models import HomeAccess, Holiday, Home, Membership
from domovoy.apps.regular_job.models import RegularJobDefinition, RegularJobInstance
from domovoy.apps.regular_job.rules import (
    CalendarQuery,
    CriticalityLevel,
    RuleCalendar,
    RuleDelay,
    Ruleset,
)
from domovoy.apps.regular_job.stats import get_statistics
from domovoy.apps.regular_job.utils import before_midnight
from domovoy.testing import ApiClient, make_user

User = get_user_model()


class DatabaseCompatibilityTests(TestCase):
    """Behaviour that must match on SQLite and Postgres (see issue #10)."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="a@example.com", email="a@example.com", name_full="A"
        )
        cls.home = Home.objects.create(name="Home")
        Membership.objects.create(user=cls.user, home=cls.home)

    def make_job(self, **kwargs):
        return RegularJobDefinition.objects.create(
            home=self.home,
            name="Bins",
            value_max=10,
            value_min=1,
            value_default=5,
            **kwargs,
        )

    def test_json_fields_round_trip(self):
        ruleset = Ruleset(
            rules=[
                RuleDelay(weeks=1),
                RuleCalendar(query=CalendarQuery.WEEKDAY_NAME, match=["Mon"]),
            ]
        )
        job = self.make_job(rules=ruleset.model_dump(mode="json"))
        job.refresh_from_db()
        self.assertEqual(Ruleset.model_validate(job.rules), ruleset)
        self.assertIsNone(job.assignment_notes)

        # An empty dict must stay distinct from SQL NULL.
        job.assignment_notes = {}
        job.save()
        job.refresh_from_db()
        self.assertEqual(job.assignment_notes, {})

    def test_statistics_bucket_completions_by_utc_day(self):
        job = self.make_job()
        today = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
        yesterday = today - timedelta(days=1)
        for completed_at, value in [
            (yesterday + timedelta(minutes=1), 2),
            (yesterday + timedelta(hours=23, minutes=59), 3),
            (today + timedelta(minutes=1), 7),
        ]:
            RegularJobInstance.objects.create(
                job=job, value=value, completed_by=self.user, completed_at=completed_at
            )

        stats = get_statistics(self.user, self.home, days=3)

        self.assertEqual(stats.users[0].daily_scores, [0, 5, 7])
        self.assertEqual(
            stats.dates[-1],
            datetime.combine(today.astimezone(dt_timezone.utc).date(), datetime.min.time()),
        )


class AssignmentRegressionTests(TestCase):
    """Bugs fixed in #13 (and two found alongside them)."""

    @classmethod
    def setUpTestData(cls):
        cls.alice, cls.bob = (
            User.objects.create_user(
                username=f"{name}@example.com",
                email=f"{name}@example.com",
                name_short=name.title(),
                name_full=name.title(),
                email_verified=True,
            )
            for name in ("alice", "bob")
        )
        cls.home = Home.objects.create(name="Home")
        for user in (cls.alice, cls.bob):
            Membership.objects.create(user=user, home=cls.home)

    def make_job(self, name="Bins", rules=(RuleDelay(weeks=1),), **kwargs):
        return RegularJobDefinition.objects.create(
            home=self.home,
            name=name,
            value_max=10,
            value_min=1,
            value_default=5,
            rules=Ruleset(rules=list(rules)).model_dump(mode="json"),
            **kwargs,
        )

    def list_definitions(self, query=""):
        login = Client()
        login.force_login(self.alice)
        response = Client().get(
            f"/api/regular_jobs/v1/definitions{query}",
            HTTP_X_SESSION_KEY=login.session.session_key,
        )
        self.assertEqual(response.status_code, 200, response.content[:500])
        return sorted(job["name"] for job in response.json())

    def test_assignee_filter(self):
        self.make_job("Alice's", next_assigned_to=self.alice)
        self.make_job("Bob's", next_assigned_to=self.bob)
        self.make_job("Nobody's")

        self.assertEqual(self.list_definitions(), ["Alice's", "Bob's", "Nobody's"])
        self.assertEqual(self.list_definitions("?assignee=*"), ["Alice's", "Bob's"])
        self.assertEqual(self.list_definitions(f"?assignee={self.bob.id}"), ["Bob's"])

    def test_snooze_skips_count_from_the_due_date(self):
        due = timezone.now().date() + timedelta(days=3)
        job = self.make_job(next_assigned_due_date=before_midnight(due))
        job.refresh_from_db()
        due = job.next_assigned_due_date.date()

        skips = [o for o in job.snooze_options() if o.label.startswith("Skip")]

        self.assertEqual([o.label for o in skips], [f"Skip +{i}" for i in range(1, 8)])
        self.assertEqual(
            [o.date for o in skips], [due + timedelta(weeks=i) for i in range(1, 8)]
        )

    def test_snooze_options_without_rules_or_due_date(self):
        no_rules = self.make_job(
            rules=(), next_assigned_due_date=before_midnight(timezone.now().date())
        )
        self.assertEqual(no_rules.snooze_options(), [])
        self.assertEqual(self.make_job().snooze_options(), [])

    def test_adjust_keeps_the_current_assignee(self):
        job = self.make_job(next_assigned_to=self.bob)
        for _ in range(10):
            job.adjust()
            self.assertEqual(job.next_assigned_to, self.bob)
        rolls = {p["user_id"]: p["rolls"] for p in job.assignment_notes["participants"]}
        self.assertEqual(rolls[self.bob.id], [0])
        self.assertTrue(all(1 <= r <= 6 for r in rolls[self.alice.id]))

    def test_adjust_assigns_a_new_job(self):
        job = self.make_job()
        job.adjust()
        self.assertIn(job.next_assigned_to, (self.alice, self.bob))


def first(dates):
    return next(iter(dates))


class RuleEngineTests(SimpleTestCase):
    """Ruleset.find(start) yields the dates a job may next be scheduled on."""

    START = date(2030, 1, 7)  # a Monday

    def find(self, *rules, start=START):
        return first(Ruleset(rules=list(rules)).find(start))

    def test_no_rules_allows_the_start_date(self):
        self.assertEqual(self.find(), self.START)

    def test_delay_in_days_weeks_and_months(self):
        self.assertEqual(self.find(RuleDelay(days=3)), date(2030, 1, 10))
        self.assertEqual(self.find(RuleDelay(weeks=2)), date(2030, 1, 21))
        self.assertEqual(self.find(RuleDelay(months=1)), date(2030, 2, 7))
        self.assertEqual(
            self.find(RuleDelay(days=1, weeks=1, months=1)), date(2030, 2, 15)
        )

    def test_month_delay_clamps_to_the_end_of_a_shorter_month(self):
        self.assertEqual(
            self.find(RuleDelay(months=1), start=date(2030, 1, 31)), date(2030, 2, 28)
        )

    def test_delay_yields_every_later_date(self):
        dates = Ruleset(rules=[RuleDelay(days=2)]).find(self.START)
        self.assertEqual(
            [next(dates) for _ in range(3)],
            [date(2030, 1, 9), date(2030, 1, 10), date(2030, 1, 11)],
        )

    def test_calendar_queries(self):
        def calendar(query, *match):
            return RuleCalendar(query=query, match=list(match))

        # The start date itself matches if it qualifies.
        self.assertEqual(self.find(calendar(CalendarQuery.WEEKDAY_NAME, "Monday")), self.START)
        self.assertEqual(
            self.find(calendar(CalendarQuery.WEEKDAY_NAME, "Saturday", "Sunday")),
            date(2030, 1, 12),
        )
        self.assertEqual(
            self.find(calendar(CalendarQuery.MONTH_NAME, "March")), date(2030, 3, 1)
        )
        self.assertEqual(
            self.find(calendar(CalendarQuery.MONTH_AND_DAY, "12-25")), date(2030, 12, 25)
        )
        self.assertEqual(
            self.find(calendar(CalendarQuery.WEEK_NUMBER, "03")), date(2030, 1, 21)
        )

    def test_rules_compose_in_order(self):
        delay = RuleDelay(weeks=1)
        friday = RuleCalendar(query=CalendarQuery.WEEKDAY_NAME, match=["Friday"])
        # A week later, then the next Friday.
        self.assertEqual(self.find(delay, friday), date(2030, 1, 18))
        # The first Friday is the 11th; a week after that.
        self.assertEqual(self.find(friday, delay), date(2030, 1, 18))
        # Order matters when the delay doesn't land on a match.
        three_days = RuleDelay(days=3)
        self.assertEqual(self.find(three_days, friday), date(2030, 1, 11))
        self.assertEqual(self.find(friday, three_days), date(2030, 1, 18))

    def test_rules_parse_from_stored_json(self):
        ruleset = Ruleset.model_validate(
            {
                "rules": [
                    {"rule": "delay:v1", "days": 2},
                    {"rule": "calendar:v1", "query": "%A", "match": ["Friday"]},
                ]
            }
        )
        self.assertIsInstance(ruleset.rules[0], RuleDelay)
        self.assertIsInstance(ruleset.rules[1], RuleCalendar)
        self.assertEqual(first(ruleset.find(self.START)), date(2030, 1, 11))

    def test_unknown_rule_is_rejected(self):
        with self.assertRaises(ValidationError):
            Ruleset.model_validate({"rules": [{"rule": "lunar:v1"}]})


@mock.patch("domovoy.apps.regular_job.models.random", return_value=0.5)
@mock.patch("domovoy.apps.regular_job.models.randrange", return_value=3)
class AssignmentTests(TestCase):
    """RegularJobDefinition.assign(), with every die rolling 3.

    With equal dice, fewer dice means a lower total, so a member's score (more
    score, more dice) decides who is picked.
    """

    D = date(2030, 1, 7)  # baseline; the weekly rule makes the ideal date D+7

    @classmethod
    def setUpTestData(cls):
        cls.home = Home.objects.create(name="Home", d6_cost=60, d6_min=1, d6_max=4)
        cls.alice, cls.bob = make_user("alice"), make_user("bob")
        cls.alice_m = Membership.objects.create(user=cls.alice, home=cls.home, score=0)
        cls.bob_m = Membership.objects.create(user=cls.bob, home=cls.home, score=180)

    def make_job(self, criticality=CriticalityLevel.LOW, rules=(RuleDelay(days=7),)):
        return RegularJobDefinition.objects.create(
            home=self.home,
            name="Bins",
            value_max=10,
            value_min=1,
            value_default=5,
            criticality=criticality,
            rules=Ruleset(rules=list(rules)).model_dump(mode="json"),
        )

    def away(self, membership, first_day, last_day):
        Holiday.objects.create(
            membership=membership,
            note="Away",
            from_date=before_midnight(self.D + timedelta(days=first_day)),
            to_date=before_midnight(self.D + timedelta(days=last_day)),
        )

    def assign(self, job):
        return job.assign(override_date=self.D)

    def day(self, n):
        return self.D + timedelta(days=n)

    def test_dice_count_follows_score(self, *_):
        carol = make_user("carol")
        Membership.objects.create(user=carol, home=self.home, score=600)
        result = self.assign(self.make_job())
        dice = {p.user_id: len(p.rolls) for p in result.participants}
        # 0 // 60 = 0 -> d6_min 1; 180 // 60 = 3; 600 // 60 = 10 -> d6_max 4
        self.assertEqual(dice, {self.alice.id: 1, self.bob.id: 3, carol.id: 4})

    def test_lowest_total_gets_the_job(self, *_):
        result = self.assign(self.make_job())
        self.assertEqual(result.ideal_date, self.day(7))
        self.assertEqual(result.assignee, self.alice.id)
        self.assertEqual(result.selected_date, self.day(7))
        self.assertEqual(result.remark, "Perfect")
        self.assertEqual([p.user_id for p in result.participants], [self.alice.id, self.bob.id])

    def test_members_left_out_of_assignment_are_never_picked(self, *_):
        self.alice_m.job_assignment = False  # alice would otherwise win
        self.alice_m.save()
        result = self.assign(self.make_job())
        self.assertEqual(result.assignee, self.bob.id)
        self.assertEqual([p.user_id for p in result.participants], [self.bob.id])

    def test_nobody_in_assignment_means_no_assignment(self, *_):
        Membership.objects.filter(home=self.home).update(job_assignment=False)
        self.assertIsNone(self.assign(self.make_job()))

    def test_no_rules_means_no_assignment(self, *_):
        self.assertIsNone(self.assign(self.make_job(rules=())))

    def test_rules_that_never_match_mean_no_assignment(self, *_):
        never = RuleCalendar(query=CalendarQuery.MONTH_AND_DAY, match=["02-30"])
        self.assertIsNone(self.assign(self.make_job(rules=(never,))))

    def test_queries_do_not_grow_with_members(self, *_):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        def queries(criticality):
            job = RegularJobDefinition.objects.get(pk=self.make_job(criticality).pk)
            with CaptureQueriesContext(connection) as captured:
                self.assign(job)
            return len(captured)

        self.away(self.alice_m, 5, 12)
        self.away(self.bob_m, 5, 12)
        two = {c: queries(c) for c in CriticalityLevel}
        for name in ("carol", "dave"):
            m = Membership.objects.create(user=make_user(name), home=self.home)
            self.away(m, 5, 12)
        four = {c: queries(c) for c in CriticalityLevel}
        self.assertEqual(two, four)
        # The job's home, then memberships with users, then holidays.
        self.assertEqual(set(four.values()), {3})

    def test_low_criticality_waits_for_the_assignee(self, *_):
        self.away(self.alice_m, 5, 10)
        result = self.assign(self.make_job(CriticalityLevel.LOW))
        self.assertEqual(result.assignee, self.alice.id)
        self.assertEqual(result.selected_date, self.day(11))
        self.assertEqual(result.remark, "Job can be delayed")

    def test_medium_criticality_switches_to_someone_available(self, *_):
        self.away(self.alice_m, 5, 10)
        result = self.assign(self.make_job(CriticalityLevel.MEDIUM))
        self.assertEqual(result.assignee, self.bob.id)
        self.assertEqual(result.selected_date, self.day(7))

    def test_medium_criticality_picks_the_earliest_return(self, *_):
        self.away(self.alice_m, 5, 12)
        self.away(self.bob_m, 5, 10)
        result = self.assign(self.make_job(CriticalityLevel.MEDIUM))
        self.assertEqual(result.assignee, self.bob.id)
        self.assertEqual(result.selected_date, self.day(11))
        self.assertEqual(result.remark, "Closest available")

    def test_high_criticality_schedules_before_the_holiday(self, *_):
        self.away(self.alice_m, 5, 12)
        self.away(self.bob_m, 5, 12)
        result = self.assign(self.make_job(CriticalityLevel.HIGH))
        self.assertEqual(result.selected_date, self.day(4))
        self.assertIn(result.assignee, (self.alice.id, self.bob.id))
        self.assertEqual(result.remark, "Scheduled before holiday")

    def test_high_criticality_with_nobody_free_before_the_ideal_date(self, *_):
        self.away(self.alice_m, -1, 12)
        self.away(self.bob_m, -1, 12)
        result = self.assign(self.make_job(CriticalityLevel.HIGH))
        self.assertEqual(result.assignee, self.alice.id)
        self.assertEqual(result.selected_date, self.day(13))
        self.assertEqual(result.remark, "Failed to find a good date")


class ClaimTests(TestCase):
    """RegularJobDefinition.claim(): scoring, normalisation and reassignment."""

    @classmethod
    def setUpTestData(cls):
        cls.home = Home.objects.create(name="Home")
        cls.alice, cls.bob = make_user("alice"), make_user("bob")
        Membership.objects.create(user=cls.alice, home=cls.home)
        Membership.objects.create(user=cls.bob, home=cls.home)

    def make_job(self, home=None, **kwargs):
        defaults = dict(
            home=home or self.home,
            name="Bins",
            value_max=20,
            value_min=2,
            value_default=10,
            rules=Ruleset(rules=[RuleDelay(weeks=1)]).model_dump(mode="json"),
        )
        defaults.update(kwargs)
        return RegularJobDefinition.objects.create(**defaults)

    def scores(self):
        return {
            m.user_id: m.score for m in Membership.objects.filter(home=self.home)
        }

    def test_value_is_clamped_to_the_job_range(self):
        job = self.make_job()
        self.assertEqual(job.validate_value(None), 10)
        self.assertEqual(job.validate_value(1), 2)
        self.assertEqual(job.validate_value(99), 20)
        self.assertEqual(job.validate_value(7), 7)

    def test_zero_means_zero_not_the_default(self):
        self.assertEqual(self.make_job().validate_value(0), 2)  # clamped to min
        self.assertEqual(self.make_job(value_min=0).validate_value(0), 0)

    def test_scores_are_normalised_so_the_lowest_is_zero(self):
        job = self.make_job()
        self.assertEqual(job.claim(self.alice, 5), 5)
        self.assertEqual(self.scores(), {self.alice.id: 5, self.bob.id: 0})

        self.assertEqual(job.claim(self.bob, 12), 12)
        # bob 12, alice 5 -> subtract 5 from everyone, carried into base_score
        self.assertEqual(self.scores(), {self.alice.id: 0, self.bob.id: 7})
        self.home.refresh_from_db()
        self.assertEqual(self.home.base_score, 5)

    def test_a_member_left_out_of_assignment_doesnt_hold_scores_down(self):
        carol = make_user("carol")
        Membership.objects.create(user=carol, home=self.home, job_assignment=False)
        job = self.make_job()
        job.claim(self.alice, 5)
        job.claim(self.bob, 12)
        # Normalised over alice and bob: carol, who never scores, would
        # otherwise keep the lowest score at 0. She stops at 0.
        self.assertEqual(self.scores(), {self.alice.id: 0, self.bob.id: 7, carol.id: 0})
        self.home.refresh_from_db()
        self.assertEqual(self.home.base_score, 5)
        # She can still do a job.
        job.claim(carol, 9)
        self.assertEqual(self.scores(), {self.alice.id: 0, self.bob.id: 7, carol.id: 9})

    def test_single_member_home(self):
        home = Home.objects.create(name="Solo")
        Membership.objects.create(user=self.alice, home=home)
        job = self.make_job(home=home)
        job.claim(self.alice, 6)
        home.refresh_from_db()
        self.assertEqual(home.memberships.get().score, 0)
        self.assertEqual(home.base_score, 6)

    def test_home_without_members(self):
        home = Home.objects.create(name="Empty")
        job = self.make_job(home=home)
        job.claim(self.alice, 6)
        home.refresh_from_db()
        self.assertEqual(home.base_score, 0)
        self.assertEqual(job.instances.get().value, 6)
        self.assertIsNone(job.next_assigned_to)  # nobody to hand it to

    def overdue_job(self):
        return self.make_job(
            next_assigned_to=self.alice,
            open_for_days=2,
            next_assigned_due_date=timezone.now() - timedelta(days=4, hours=1),
        )

    def test_no_bonus_for_a_late_job(self):
        # Someone else's job, 4 days overdue: only its own points, for
        # whoever does it.
        self.assertEqual(self.overdue_job().claim(self.bob), 10)
        self.assertEqual(self.overdue_job().claim(self.alice), 10)
        self.assertEqual(self.scores(), {self.alice.id: 0, self.bob.id: 0})

    def test_claim_records_an_instance_and_reassigns(self):
        job = self.make_job(next_assigned_to=self.alice)
        job.claim(self.bob, 4)
        instance = job.instances.get()
        self.assertEqual((instance.value, instance.completed_by), (4, self.bob))
        self.assertIsNotNone(instance.completed_at)
        job.refresh_from_db()
        self.assertIn(job.next_assigned_to, (self.alice, self.bob))
        self.assertIsNotNone(job.next_assigned_due_date)
        self.assertEqual(job.assignment_notes["assignee"], job.next_assigned_to_id)


class JobApiPermissionTests(TestCase):
    """A member only ever sees and changes their own homes' jobs."""

    @classmethod
    def setUpTestData(cls):
        cls.alice, cls.bob = make_user("alice"), make_user("bob")
        cls.home_a = Home.objects.create(name="A")
        cls.home_b = Home.objects.create(name="B")
        Membership.objects.create(user=cls.alice, home=cls.home_a, home_access=HomeAccess.EDIT)
        Membership.objects.create(user=cls.bob, home=cls.home_b, home_access=HomeAccess.EDIT)
        rules = Ruleset(rules=[RuleDelay(weeks=1)]).model_dump(mode="json")
        job = dict(value_max=10, value_min=1, value_default=5, rules=rules)
        cls.job_a = RegularJobDefinition.objects.create(home=cls.home_a, name="A's", **job)
        cls.job_b = RegularJobDefinition.objects.create(home=cls.home_b, name="B's", **job)

    def setUp(self):
        self.api = ApiClient(self.alice)

    def url(self, job, suffix=""):
        return f"/api/regular_jobs/v1/definitions/{job.id}{suffix}"

    def test_list_only_shows_own_homes(self):
        names = [j["name"] for j in self.api.get("/api/regular_jobs/v1/definitions").json()]
        self.assertEqual(names, ["A's"])

    def test_other_homes_jobs_are_not_found(self):
        b = self.job_b
        responses = {
            "instances": self.api.get(self.url(b, "/instances")),
            "claim": self.api.post_json(self.url(b, "/instances"), {"value": 3}),
            "edit": self.api.patch_json(self.url(b), {"name": "Mine now"}),
            "snooze options": self.api.get(self.url(b, "/snooze")),
            "snooze": self.api.post(self.url(b, "/snooze") + "?new_date=2030-01-01"),
        }
        self.assertEqual({k: r.status_code for k, r in responses.items()}, dict.fromkeys(responses, 404))
        b.refresh_from_db()
        self.assertEqual((b.name, b.instances.count()), ("B's", 0))

    def create_job(self, home, name):
        return self.api.post_json(
            f"/api/regular_jobs/v1/definitions?home_id={home.id}",
            {"name": name, "description": "", "value_max": 5, "value_min": 1, "value_default": 2},
        )

    def test_create_a_job_in_own_home(self):
        self.assertEqual(self.create_job(self.home_a, "Hoover").status_code, 200)
        self.assertTrue(self.home_a.regular_jobs.filter(name="Hoover").exists())

    def test_cannot_create_a_job_in_another_home(self):
        self.assertEqual(self.create_job(self.home_b, "Sneaky").status_code, 404)
        self.assertFalse(self.home_b.regular_jobs.filter(name="Sneaky").exists())

    def test_claiming_own_job(self):
        response = self.api.post_json(self.url(self.job_a, "/instances"), {"value": 3})
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(response.json()["value"], 3)

    def test_requires_a_session(self):
        self.assertEqual(Client().get("/api/regular_jobs/v1/definitions").status_code, 401)


@mock.patch("domovoy.apps.regular_job.models.random", return_value=0.5)
@mock.patch("domovoy.apps.regular_job.models.randrange", return_value=3)
class JobAccessTests(TestCase):
    """With view access a member does (and snoozes) their own jobs; changing
    the home's jobs needs edit access."""

    API = "/api/regular_jobs/v1"

    @classmethod
    def setUpTestData(cls):
        cls.alice, cls.bob = make_user("alice"), make_user("bob")
        cls.home = Home.objects.create(name="Home")
        cls.alice_m = Membership.objects.create(user=cls.alice, home=cls.home)  # view
        cls.bob_m = Membership.objects.create(
            user=cls.bob, home=cls.home, home_access=HomeAccess.EDIT
        )
        rules = Ruleset(rules=[RuleDelay(weeks=1)]).model_dump(mode="json")
        job = dict(home=cls.home, value_max=10, value_min=1, value_default=5, rules=rules)
        cls.alices = RegularJobDefinition.objects.create(name="Alice's", next_assigned_to=cls.alice, **job)
        cls.bobs = RegularJobDefinition.objects.create(name="Bob's", next_assigned_to=cls.bob, **job)

    def url(self, job, suffix=""):
        return f"{self.API}/definitions/{job.id}{suffix}"

    def test_view_access_cant_change_jobs(self, *_):
        alice, bob = ApiClient(self.alice), ApiClient(self.bob)
        one_off = bob.post_json(f"{self.API}/one_off_jobs?home_id={self.home.id}", {"name": "Once"})
        self.assertEqual(one_off.status_code, 200)
        new_job = {"name": "New job", "description": "", "value_max": 5, "value_min": 1, "value_default": 2}
        responses = {
            "create": alice.post_json(f"{self.API}/definitions?home_id={self.home.id}", new_job),
            "edit": alice.patch_json(self.url(self.alices), {"name": "Renamed"}),
            "create one-off": alice.post_json(
                f"{self.API}/one_off_jobs?home_id={self.home.id}", {"name": "Mine"}
            ),
            "edit one-off": alice.patch_json(
                f"{self.API}/one_off_jobs/{one_off.json()['id']}", {"name": "Mine"}
            ),
            "deactivate": alice.post(self.url(self.bobs, "/deactivate")),
            "reactivate": alice.post(self.url(self.bobs, "/reactivate")),
            "snooze someone else's": alice.post(self.url(self.bobs, "/snooze") + "?new_date=2030-01-01"),
        }
        self.assertEqual(
            {k: r.status_code for k, r in responses.items()}, dict.fromkeys(responses, 403)
        )
        self.assertEqual(self.home.regular_jobs.filter(name__in=["New job", "Mine", "Renamed"]).count(), 0)
        self.assertTrue(RegularJobDefinition.objects.get(pk=self.bobs.pk).active)

    def test_view_access_does_and_snoozes_own_jobs(self, *_):
        alice = ApiClient(self.alice)
        self.assertEqual(alice.post(self.url(self.alices, "/snooze") + "?new_date=2030-01-01").status_code, 200)
        self.assertEqual(alice.post_json(self.url(self.bobs, "/instances"), {"value": 3}).status_code, 200)

    def test_edit_access_changes_any_job(self, *_):
        bob = ApiClient(self.bob)
        self.assertEqual(bob.patch_json(self.url(self.alices), {"name": "Renamed"}).status_code, 200)
        self.assertEqual(bob.post(self.url(self.alices, "/snooze") + "?new_date=2030-01-01").status_code, 200)

    def test_leaving_assignment_hands_on_current_jobs(self, *_):
        response = ApiClient(self.bob).patch_json(
            f"/api/homes/v1/homes/{self.home.id}/members/{self.alice.id}", {"job_assignment": False}
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertFalse(response.json()["job_assignment"])
        self.alices.refresh_from_db()
        self.assertEqual(self.alices.next_assigned_to, self.bob)


    def test_leaving_hands_on_current_jobs(self, *_):
        response = ApiClient(self.alice).delete(
            f"/api/homes/v1/homes/{self.home.id}/members/{self.alice.id}"
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.alices.refresh_from_db()
        self.assertEqual(self.alices.next_assigned_to, self.bob)


class BeforeMidnightTests(SimpleTestCase):
    """Deadlines are 23:59 London time, stored as UTC."""

    def utc(self, *args):
        return datetime(*args, tzinfo=dt_timezone.utc)

    def test_winter_and_summer(self):
        self.assertEqual(before_midnight(date(2030, 1, 7)), self.utc(2030, 1, 7, 23, 59))
        self.assertEqual(before_midnight(date(2030, 7, 1)), self.utc(2030, 7, 1, 22, 59))

    def test_days_the_clocks_change(self):
        # BST starts at 01:00 UTC on 31 March 2030 and ends on 27 October.
        self.assertEqual(before_midnight(date(2030, 3, 31)), self.utc(2030, 3, 31, 22, 59))
        self.assertEqual(before_midnight(date(2030, 10, 27)), self.utc(2030, 10, 27, 23, 59))

    def test_aware_datetimes_use_their_london_day(self):
        # 23:30 UTC on 1 July is 00:30 on 2 July in London.
        self.assertEqual(
            before_midnight(self.utc(2030, 7, 1, 23, 30)), self.utc(2030, 7, 2, 22, 59)
        )

    def test_naive_datetimes_are_local(self):
        self.assertEqual(
            before_midnight(datetime(2030, 7, 1, 8, 0)), self.utc(2030, 7, 1, 22, 59)
        )

    def test_other_timezones(self):
        self.assertEqual(
            before_midnight(date(2030, 1, 7), "America/New_York"), self.utc(2030, 1, 8, 4, 59)
        )


class ActivityApiTests(TestCase):
    """The profile page's statistics and completion feed stay within your homes."""

    @classmethod
    def setUpTestData(cls):
        cls.alice, cls.bob, cls.carol = make_user("alice"), make_user("bob"), make_user("carol")
        cls.home = Home.objects.create(name="Flat")
        cls.other_home = Home.objects.create(name="Elsewhere")
        Membership.objects.create(user=cls.alice, home=cls.home)
        Membership.objects.create(user=cls.bob, home=cls.home)
        Membership.objects.create(user=cls.carol, home=cls.other_home)
        rules = Ruleset(rules=[RuleDelay(weeks=1)]).model_dump(mode="json")
        job = dict(value_max=10, value_min=1, value_default=5, rules=rules)
        cls.bins = RegularJobDefinition.objects.create(home=cls.home, name="Bins", **job)
        cls.other_job = RegularJobDefinition.objects.create(
            home=cls.other_home, name="Not yours", **job
        )
        now = timezone.now()
        cls.now = now

        def done(user, job, hours_ago, value, due_hours_ago=None):
            return RegularJobInstance.objects.create(
                job=job,
                value=value,
                completed_by=user,
                completed_at=now - timedelta(hours=hours_ago),
                due_at=None if due_hours_ago is None else now - timedelta(hours=due_hours_ago),
            )

        cls.alice_early = done(cls.alice, cls.bins, 50, 3, due_hours_ago=10)  # before due
        cls.bob_late = done(cls.bob, cls.bins, 30, 7, due_hours_ago=40)  # after due
        cls.alice_undated = done(cls.alice, cls.bins, 2, 5)  # no due date
        done(cls.carol, cls.other_job, 1, 9)

    def setUp(self):
        self.api = ApiClient(self.alice)

    def feed(self, query=""):
        response = self.api.get(f"/api/regular_jobs/v1/instances{query}")
        self.assertEqual(response.status_code, 200, response.content[:300])
        return response.json()

    def test_feed_is_newest_first_and_only_your_homes(self):
        items = self.feed()
        self.assertEqual(
            [i["id"] for i in items],
            [self.alice_undated.id, self.bob_late.id, self.alice_early.id],
        )
        self.assertEqual(
            {k: items[1][k] for k in ("job_name", "home_id", "value", "completed_by_id")},
            {"job_name": "Bins", "home_id": self.home.id, "value": 7, "completed_by_id": self.bob.id},
        )

    def test_feed_on_time_flag(self):
        on_time = {i["id"]: i["on_time"] for i in self.feed()}
        self.assertEqual(
            on_time,
            {self.alice_early.id: True, self.bob_late.id: False, self.alice_undated.id: None},
        )

    def test_feed_filters_and_paging(self):
        mine = self.feed(f"?user_id={self.alice.id}")
        self.assertEqual({i["completed_by_id"] for i in mine}, {self.alice.id})
        recent = self.feed(f"?since={(self.now - timedelta(hours=40)).isoformat().replace('+', '%2B')}")
        self.assertEqual(len(recent), 2)
        first_page = self.feed("?limit=2")
        rest = self.feed(f"?before={first_page[-1]['completed_at'].replace('+', '%2B')}")
        self.assertEqual([i["id"] for i in first_page + rest], [i["id"] for i in self.feed()])
        self.assertEqual(self.feed(f"?home_id={self.other_home.id}"), [])

    def test_statistics_for_your_home_only(self):
        response = self.api.get(f"/api/regular_jobs/v1/statistics?home_id={self.home.id}&days=7")
        self.assertEqual(response.status_code, 200, response.content[:300])
        stats = response.json()
        self.assertEqual(len(stats["dates"]), 7)
        self.assertEqual(stats["self"], self.alice.id)
        by_name = {u["name_short"]: sum(u["daily_scores"]) for u in stats["users"]}
        self.assertEqual(by_name, {"Alice": 8, "Bob": 7})
        other = self.api.get(f"/api/regular_jobs/v1/statistics?home_id={self.other_home.id}")
        self.assertEqual(other.status_code, 404)

    def test_statistics_window_is_bounded(self):
        for days in (0, 366):
            response = self.api.get(
                f"/api/regular_jobs/v1/statistics?home_id={self.home.id}&days={days}"
            )
            self.assertEqual(response.status_code, 422, days)


class ClaimOccurrenceTests(TestCase):
    """A claim names the occurrence it completes, so repeating it can't count twice."""

    @classmethod
    def setUpTestData(cls):
        cls.alice, cls.bob = make_user("alice"), make_user("bob")
        cls.home = Home.objects.create(name="Flat")
        Membership.objects.create(user=cls.alice, home=cls.home, home_access=HomeAccess.EDIT)
        Membership.objects.create(user=cls.bob, home=cls.home, home_access=HomeAccess.EDIT)

    def setUp(self):
        self.api = ApiClient(self.alice)
        rules = Ruleset(rules=[RuleDelay(days=1)]).model_dump(mode="json")
        self.job = RegularJobDefinition.objects.create(
            home=self.home, name="Feed the cat", value_max=5, value_min=5, value_default=5,
            rules=rules,
        )
        self.job.adjust()
        self.job.save()
        self.url = f"/api/regular_jobs/v1/definitions/{self.job.id}"

    def seen(self):
        """The occurrence as the client received it: the job's next_assigned_date."""
        return self.api.get("/api/regular_jobs/v1/definitions").json()[0]["next_assigned_date"]

    def claim(self, assigned_at=None):
        body = {} if assigned_at is None else {"assigned_at": assigned_at}
        return self.api.post_json(f"{self.url}/instances", body)

    def scores(self):
        return sorted(Membership.objects.filter(home=self.home).values_list("score", flat=True))

    def test_repeating_a_claim_is_refused(self):
        # A daily job done early is due "tomorrow" again, so the due date
        # alone can't tell the occurrences apart; the assignment time can.
        due_before = self.job.next_assigned_due_date
        seen = self.seen()
        first = self.claim(seen)
        self.assertEqual(first.status_code, 200, first.content[:300])
        scores_after_first = self.scores()

        self.job.refresh_from_db()
        self.assertEqual(self.job.next_assigned_due_date, due_before)
        repeat = self.claim(seen)
        self.assertEqual(repeat.status_code, 409)
        self.assertEqual(self.job.instances.count(), 1)
        self.assertEqual(self.scores(), scores_after_first)

    def test_response_has_the_job_as_it_is_now(self):
        seen = self.seen()
        response = self.claim(seen).json()
        self.assertNotEqual(response["definition"]["next_assigned_date"], seen)
        self.assertEqual(response["definition"]["next_assigned_date"], self.seen())

    def test_the_next_occurrence_can_be_claimed(self):
        self.assertEqual(self.claim(self.seen()).status_code, 200)
        self.assertEqual(self.claim(self.seen()).status_code, 200)
        self.assertEqual(self.job.instances.count(), 2)

    def test_claim_without_a_due_date_still_works(self):
        self.assertEqual(self.claim().status_code, 200)
        self.assertEqual(self.claim().status_code, 200)
        self.assertEqual(self.job.instances.count(), 2)

    def snooze(self, assigned_at, days=5):
        new_date = (timezone.now() + timedelta(days=days)).date().isoformat()
        query = f"?new_date={new_date}&assigned_at={assigned_at.replace('+', '%2B')}"
        return self.api.post(f"{self.url}/snooze{query}")

    def test_a_stale_snooze_is_refused(self):
        seen = self.seen()
        self.assertEqual(self.claim(seen).status_code, 200)
        before = self.seen()
        self.assertEqual(self.snooze(seen).status_code, 409)
        self.assertEqual(self.seen(), before)

    def test_snooze_returns_the_job(self):
        response = self.snooze(self.seen())
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(response.json()["next_assigned_date"], self.seen())


class UpkeepTests(TestCase):
    """The ideal points per week, and points actually done."""

    START = date(2026, 1, 5)  # a Monday

    def rate(self, *rules):
        from domovoy.apps.regular_job.upkeep import occurrences_per_week

        return occurrences_per_week(Ruleset(rules=list(rules)), start=self.START)

    def test_rates_from_rules(self):
        weekday = lambda *days: RuleCalendar(query=CalendarQuery.WEEKDAY_NAME, match=list(days))  # noqa: E731
        self.assertEqual(self.rate(RuleDelay(days=1)), 7)
        self.assertEqual(self.rate(RuleDelay(weeks=1)), 1)
        self.assertEqual(self.rate(RuleDelay(weeks=2)), 0.5)
        self.assertAlmostEqual(self.rate(RuleDelay(months=1)), 12 / 52, places=2)
        self.assertEqual(self.rate(weekday("Monday")), 1)
        self.assertAlmostEqual(self.rate(weekday("Saturday", "Sunday")), 2, places=1)
        # At least 3 days apart, and only at weekends: Sat, then the next Sat.
        self.assertEqual(self.rate(RuleDelay(days=3), weekday("Saturday", "Sunday")), 1)
        never = RuleCalendar(query=CalendarQuery.MONTH_AND_DAY, match=["02-30"])
        self.assertEqual(self.rate(never), 0)
        self.assertEqual(self.rate(), 0)

    @classmethod
    def setUpTestData(cls):
        cls.alice, cls.bob = make_user("alice"), make_user("bob")
        cls.home = Home.objects.create(name="Flat")
        cls.other = Home.objects.create(name="Elsewhere")
        Membership.objects.create(user=cls.alice, home=cls.home)
        Membership.objects.create(user=cls.bob, home=cls.other)

        def job(home, name, rules, value):
            return RegularJobDefinition.objects.create(
                home=home, name=name, value_min=value, value_max=value, value_default=value,
                rules=Ruleset(rules=rules).model_dump(mode="json"),
            )

        cls.daily = job(cls.home, "Feed the cat", [RuleDelay(days=1)], 2)  # 14 a week
        cls.weekly = job(cls.home, "Bins", [RuleDelay(weeks=1)], 5)  # 5 a week
        job(cls.home, "Unscheduled", [], 9)  # no rules: not part of the ideal
        job(cls.other, "Not yours", [RuleDelay(days=1)], 50)
        now = timezone.now()
        RegularJobInstance.objects.create(
            job=cls.weekly, value=5, completed_by=cls.alice, completed_at=now,
            due_at=now - timedelta(days=2),
        )
        RegularJobInstance.objects.create(
            job=cls.daily, value=2, completed_by=cls.alice, completed_at=now - timedelta(days=1),
            due_at=now,
        )
        RegularJobInstance.objects.create(
            job=cls.daily, value=2, completed_by=cls.alice, completed_at=now - timedelta(days=1)
        )

    def test_ideal_and_actual(self):
        response = ApiClient(self.alice).get(
            f"/api/regular_jobs/v1/upkeep?home_id={self.home.id}&days=7"
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        upkeep = response.json()
        self.assertEqual(upkeep["ideal_per_week"], 19)
        self.assertEqual([j["name"] for j in upkeep["jobs"]], ["Feed the cat", "Bins"])
        self.assertEqual(len(upkeep["daily_points"]), 7)
        self.assertEqual(upkeep["daily_points"][-2:], [4, 5])
        # Yesterday: one on time, one with no due date. Today: one late.
        self.assertEqual(upkeep["daily_jobs"][-2:], [2, 1])
        self.assertEqual(upkeep["daily_on_time"][-2:], [1, 0])
        self.assertEqual(upkeep["daily_late"][-2:], [0, 1])
        self.assertEqual(upkeep["daily_jobs"][:-2], [0] * 5)

    def test_only_your_homes(self):
        response = ApiClient(self.alice).get(f"/api/regular_jobs/v1/upkeep?home_id={self.other.id}")
        self.assertEqual(response.status_code, 404)

    def test_who_earned_the_points(self):
        carol = make_user("carol")
        Membership.objects.create(user=carol, home=self.home)  # a member, no points yet
        # bob isn't a member (any more): his job still counts, and he's listed.
        RegularJobInstance.objects.create(
            job=self.daily, value=2, completed_by=self.bob, completed_at=timezone.now()
        )
        upkeep = ApiClient(self.alice).get(
            f"/api/regular_jobs/v1/upkeep?home_id={self.home.id}&days=7"
        ).json()
        people = {c["name"]: c["daily_points"][-2:] for c in upkeep["contributors"]}
        self.assertEqual(people, {"Alice": [4, 5], "Bob": [0, 2], "Carol": [0, 0]})
        self.assertEqual(
            [c["user_id"] for c in upkeep["contributors"]], sorted([self.alice.id, self.bob.id, carol.id])
        )
        # The contributions add up to the day's points.
        self.assertEqual(
            [sum(day) for day in zip(*(c["daily_points"] for c in upkeep["contributors"]))],
            upkeep["daily_points"],
        )


class OneOffJobTests(TestCase):
    """Jobs done once, by anyone: set up by hand, never rescheduled."""

    API = "/api/regular_jobs/v1"

    @classmethod
    def setUpTestData(cls):
        cls.alice, cls.bob = make_user("alice"), make_user("bob")
        cls.home = Home.objects.create(name="Flat")
        cls.other = Home.objects.create(name="Elsewhere")
        Membership.objects.create(user=cls.alice, home=cls.home, home_access=HomeAccess.EDIT)
        Membership.objects.create(user=cls.bob, home=cls.home, home_access=HomeAccess.EDIT)
        Membership.objects.create(user=cls.alice, home=cls.other, home_access=HomeAccess.EDIT)

    def create(self, home=None, **fields):
        body = {"name": "Paint the shed", **fields}
        return ApiClient(self.alice).post_json(
            f"{self.API}/one_off_jobs?home_id={(home or self.home).id}", body
        )

    def claim(self, job_id, user=None):
        return ApiClient(user or self.bob).post_json(f"{self.API}/definitions/{job_id}/instances")

    def listed(self):
        response = ApiClient(self.alice).get(f"{self.API}/definitions?home_id={self.home.id}")
        return [j["name"] for j in response.json()]

    def test_defaults(self):
        response = self.create()
        self.assertEqual(response.status_code, 200, response.content[:300])
        job = response.json()
        self.assertEqual(job["kind"], "one_off")
        self.assertEqual((job["value_min"], job["value_default"], job["value_max"]), (60, 60, 60))
        self.assertEqual(job["criticality"], "M")
        self.assertIsNone(job["next_assigned_to"])  # anyone can do it
        self.assertIsNone(job["next_assigned_due_date"])
        self.assertIsNone(job["waiting_for"])
        self.assertEqual(job["rules"], {"rules": []})

    def test_dates_are_whole_days_in_the_homes_time(self):
        job = self.create(start_date="2027-03-01", due_date="2027-03-05", value=30, priority="H").json()
        self.assertEqual(job["next_assigned_start_date"], "2027-03-01T00:00:00Z")  # GMT in March
        self.assertEqual(job["next_assigned_due_date"], "2027-03-05T23:59:00Z")
        self.assertEqual((job["value_default"], job["criticality"]), (30, "H"))

    def test_deadline_before_start_is_refused(self):
        response = self.create(start_date="2027-03-05", due_date="2027-03-01")
        self.assertEqual(response.status_code, 422)

    def test_done_once_then_gone(self):
        job = self.create().json()
        self.assertIn("Paint the shed", self.listed())
        response = self.claim(job["id"])
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(response.json()["value"], 60)
        self.assertEqual(Membership.objects.get(user=self.bob, home=self.home).score, 60)
        self.assertNotIn("Paint the shed", self.listed())
        # A second claim, with or without naming the occurrence, is refused.
        self.assertEqual(self.claim(job["id"]).status_code, 409)
        self.assertEqual(
            ApiClient(self.bob)
            .post_json(
                f"{self.API}/definitions/{job['id']}/instances",
                {"assigned_at": job["next_assigned_date"]},
            )
            .status_code,
            409,
        )
        self.assertEqual(RegularJobInstance.objects.filter(job_id=job["id"]).count(), 1)

    def test_waits_for_another_one_off(self):
        first = self.create(name="Buy paint").json()
        second = self.create(name="Paint the shed", blocked_by=first["id"]).json()
        self.assertEqual(second["waiting_for"], first["id"])
        response = self.claim(second["id"])
        self.assertEqual(response.status_code, 400)
        self.assertIn("Buy paint", response.json()["detail"])
        self.assertEqual(self.claim(first["id"]).status_code, 200)
        listed = ApiClient(self.alice).get(f"{self.API}/definitions?home_id={self.home.id}").json()
        self.assertIsNone(next(j for j in listed if j["id"] == second["id"])["waiting_for"])
        # Its link to the finished job can be kept when it's edited.
        response = ApiClient(self.alice).patch_json(
            f"{self.API}/one_off_jobs/{second['id']}",
            {"name": "Paint the shed green", "blocked_by": first["id"]},
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertIsNone(response.json()["waiting_for"])
        self.assertEqual(self.claim(second["id"]).status_code, 200)

    def test_what_it_can_wait_for(self):
        regular = RegularJobDefinition.objects.create(
            home=self.home, name="Bins", value_min=1, value_max=1, value_default=1
        )
        elsewhere = self.create(home=self.other, name="Fix the gate").json()
        done = self.create(name="Buy paint").json()
        self.claim(done["id"])
        for blocked_by in (regular.id, elsewhere["id"], done["id"], 999999):
            with self.subTest(blocked_by=blocked_by):
                self.assertEqual(self.create(blocked_by=blocked_by).status_code, 400)

    def test_no_waiting_in_a_circle(self):
        first = self.create(name="First").json()
        second = self.create(name="Second", blocked_by=first["id"]).json()
        response = ApiClient(self.alice).patch_json(
            f"{self.API}/one_off_jobs/{first['id']}", {"name": "First", "blocked_by": second["id"]}
        )
        self.assertEqual(response.status_code, 400)
        response = ApiClient(self.alice).patch_json(
            f"{self.API}/one_off_jobs/{first['id']}", {"name": "First", "blocked_by": first["id"]}
        )
        self.assertEqual(response.status_code, 400)

    def test_edit_keeps_it_one_off_and_its_dates(self):
        job = self.create(due_date="2027-03-05").json()
        response = ApiClient(self.alice).patch_json(
            f"{self.API}/one_off_jobs/{job['id']}",
            {"name": "Paint the shed green", "due_date": "2027-03-06", "value": 80},
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        edited = response.json()
        self.assertEqual(edited["name"], "Paint the shed green")
        self.assertEqual(edited["next_assigned_due_date"], "2027-03-06T23:59:00Z")
        self.assertEqual(edited["value_default"], 80)
        # The occurrence it names is unchanged, so a claim made from before
        # the edit still counts.
        self.assertEqual(edited["next_assigned_date"], job["next_assigned_date"])
        # adjust() (run when a regular job's rules change) leaves it alone.
        definition = RegularJobDefinition.objects.get(id=job["id"])
        definition.adjust()
        definition.refresh_from_db()
        self.assertIsNotNone(definition.next_assigned_due_date)

    def test_regular_routes_refuse_one_offs(self):
        job = self.create(due_date="2027-03-05").json()
        client = ApiClient(self.alice)
        self.assertEqual(
            client.patch_json(f"{self.API}/definitions/{job['id']}", {"name": "x"}).status_code, 400
        )
        self.assertEqual(
            client.post(f"{self.API}/definitions/{job['id']}/snooze?new_date=2027-03-09").status_code,
            400,
        )
        self.assertEqual(client.get(f"{self.API}/definitions/{job['id']}/snooze").json(), [])
        self.assertEqual(
            client.patch_json(f"{self.API}/one_off_jobs/999999", {"name": "x"}).status_code, 404
        )

    def test_only_your_homes(self):
        stranger_home = Home.objects.create(name="Not yours")
        response = ApiClient(self.bob).post_json(
            f"{self.API}/one_off_jobs?home_id={stranger_home.id}", {"name": "Sneaky"}
        )
        self.assertEqual(response.status_code, 404)

    def test_left_out_of_upkeep(self):
        job = self.create().json()
        self.claim(job["id"])
        upkeep = ApiClient(self.alice).get(f"{self.API}/upkeep?home_id={self.home.id}&days=7").json()
        self.assertEqual(sum(upkeep["daily_points"]), 0)
        self.assertEqual(upkeep["jobs"], [])
        # It does count as points earned.
        stats = ApiClient(self.alice).get(f"{self.API}/statistics?home_id={self.home.id}&days=7").json()
        bob = next(u for u in stats["users"] if u["id"] == self.bob.id)
        self.assertEqual(sum(bob["daily_scores"]), 60)


class RemoveBonusesMigrationTests(TransactionTestCase):
    """Migration 0004 takes overdue bonuses already awarded back out of
    completions' points and members' scores."""

    # dmv_user too, so users are created as they were then.
    before = [
        ("regular_job", "0003_one_off_jobs"),
        ("dmv_home", "0002_initial"),
        ("dmv_user", "0001_initial"),
    ]
    after = [("regular_job", "0004_remove_overdue_bonuses")]

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        # Fully migrated again for whatever runs next.
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_bonuses_are_taken_back(self):
        apps = self.migrate(self.before)
        User = apps.get_model("dmv_user", "DmvUser")
        Home = apps.get_model("dmv_home", "Home")
        Membership = apps.get_model("dmv_home", "Membership")
        Job = apps.get_model("regular_job", "RegularJobDefinition")
        Instance = apps.get_model("regular_job", "RegularJobInstance")

        alice, bob, carol, dave = (
            User.objects.create(username=f"{n}@example.com", email=f"{n}@example.com")
            for n in ("alice", "bob", "carol", "dave")
        )
        home = Home.objects.create(name="Flat", base_score=100)
        other = Home.objects.create(name="Elsewhere", base_score=40)
        # Normalised scores: the lowest is 0.
        Membership.objects.create(home=home, user=alice, score=17)
        Membership.objects.create(home=home, user=bob, score=0)
        Membership.objects.create(home=home, user=carol, score=0)
        Membership.objects.create(home=other, user=alice, score=6)
        Membership.objects.create(home=other, user=bob, score=0)
        job = Job.objects.create(home=home, name="Bins", value_min=1, value_max=10, value_default=5)
        elsewhere = Job.objects.create(
            home=other, name="Gate", value_min=1, value_max=10, value_default=5
        )

        def done(job, user, value, bonus=0):
            return Instance.objects.create(
                job=job, completed_by=user, value=value, bonus=bonus, completed_at=timezone.now()
            )

        with_bonus = done(job, alice, 20, bonus=12)
        plain = done(job, alice, 5)
        carols = done(job, carol, 9, bonus=5)
        left_since = done(job, dave, 7, bonus=3)  # dave is no longer a member
        untouched = done(elsewhere, alice, 6)

        apps = self.migrate(self.after)
        Instance = apps.get_model("regular_job", "RegularJobInstance")
        Membership = apps.get_model("dmv_home", "Membership")
        Home = apps.get_model("dmv_home", "Home")

        points = {i.id: (i.value, i.bonus) for i in Instance.objects.all()}
        self.assertEqual(points[with_bonus.id], (8, 0))
        self.assertEqual(points[plain.id], (5, 0))
        self.assertEqual(points[carols.id], (4, 0))
        self.assertEqual(points[left_since.id], (4, 0))
        self.assertEqual(points[untouched.id], (6, 0))

        def scores(home_name):
            return {
                m.user.username.split("@")[0]: m.score
                for m in Membership.objects.filter(home__name=home_name).select_related("user")
            }

        # alice 17 - 12 = 5, bob 0, carol 0 - 5 = -5; then shifted up by 5,
        # and the 5 taken off base_score. Each score + base_score drops by
        # exactly the bonuses that member earned.
        self.assertEqual(scores("Flat"), {"alice": 10, "bob": 5, "carol": 0})
        self.assertEqual(Home.objects.get(name="Flat").base_score, 95)
        # No bonuses there: nothing changes.
        self.assertEqual(scores("Elsewhere"), {"alice": 6, "bob": 0})
        self.assertEqual(Home.objects.get(name="Elsewhere").base_score, 40)


class CycleTests(TestCase):
    """A job's cycle: the usual gap between scheduled dates, in season."""

    START = date(2026, 1, 5)  # a Monday

    def cycle(self, *rules):
        from domovoy.apps.regular_job.cycle import cycle_days

        return cycle_days(Ruleset(rules=list(rules)), start=self.START)

    def test_cycles_from_rules(self):
        weekday = lambda *days: RuleCalendar(query=CalendarQuery.WEEKDAY_NAME, match=list(days))  # noqa: E731
        months = lambda *names: RuleCalendar(query=CalendarQuery.MONTH_NAME, match=list(names))  # noqa: E731
        self.assertEqual(self.cycle(RuleDelay(days=1)), 1)
        self.assertEqual(self.cycle(RuleDelay(weeks=1)), 7)
        self.assertEqual(self.cycle(RuleDelay(weeks=2)), 14)
        self.assertAlmostEqual(self.cycle(RuleDelay(months=1)), 30.4, places=0)
        self.assertAlmostEqual(self.cycle(RuleCalendar(query=CalendarQuery.MONTH_AND_DAY, match=["03-01"])), 365, places=0)
        # Twice a week, and five times a week: the week's own pattern counts.
        self.assertAlmostEqual(self.cycle(weekday("Saturday", "Sunday")), 3.5, places=1)
        self.assertAlmostEqual(
            self.cycle(weekday("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")), 1.4, places=1
        )
        # Weekly, but only in the summer: still weekly, the winter break left out.
        self.assertEqual(self.cycle(RuleDelay(weeks=1), months("June", "July", "August")), 7)
        # No rules, or rules that never match: no cycle.
        self.assertIsNone(self.cycle())
        self.assertIsNone(self.cycle(RuleCalendar(query=CalendarQuery.MONTH_AND_DAY, match=["02-30"])))

    def test_kept_up_to_date_on_save(self):
        home = Home.objects.create(name="Flat")
        weekly = Ruleset(rules=[RuleDelay(weeks=1)]).model_dump(mode="json")
        job = RegularJobDefinition.objects.create(
            home=home, name="Bins", value_min=1, value_max=1, value_default=1, rules=weekly
        )
        self.assertEqual(job.cycle_days, 7)
        job = RegularJobDefinition.objects.get(id=job.id)
        job.rules = Ruleset(rules=[RuleDelay(days=1)]).model_dump(mode="json")
        job.save(update_fields=["rules"])
        self.assertEqual(RegularJobDefinition.objects.get(id=job.id).cycle_days, 1)
        # Saving without changing the rules doesn't run the simulation.
        job = RegularJobDefinition.objects.get(id=job.id)
        with mock.patch("domovoy.apps.regular_job.models.cycle_days") as simulate:
            job.name = "Bins out"
            job.save()
        simulate.assert_not_called()
        # Through the API, as the app edits rules.
        alice = make_user("alice")
        Membership.objects.create(user=alice, home=home, home_access=HomeAccess.EDIT)
        response = ApiClient(alice).patch_json(
            f"/api/regular_jobs/v1/definitions/{job.id}", {"rules": {"rules": [{"rule": "delay:v1", "weeks": 2}]}}
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(response.json()["cycle_days"], 14)


class CycleMigrationTests(TransactionTestCase):
    """Migration 0006 works out the cycle of jobs that already exist."""

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_existing_jobs_get_a_cycle(self):
        homes = ("dmv_home", "0003_remove_home_overdue_bounty")
        apps = self.migrate([("regular_job", "0005_remove_regularjobinstance_bonus"), homes])
        Home = apps.get_model("dmv_home", "Home")
        Job = apps.get_model("regular_job", "RegularJobDefinition")
        home = Home.objects.create(name="Flat")
        common = dict(home=home, value_min=1, value_max=1, value_default=1)
        weekly = Job.objects.create(name="Bins", rules={"rules": [{"rule": "delay:v1", "weeks": 1}]}, **common)
        none = Job.objects.create(name="Shelf", rules={}, **common)

        apps = self.migrate([("regular_job", "0006_cycle_days"), homes])
        Job = apps.get_model("regular_job", "RegularJobDefinition")
        self.assertEqual(Job.objects.get(id=weekly.id).cycle_days, 7)
        self.assertIsNone(Job.objects.get(id=none.id).cycle_days)


class DeactivationTests(TestCase):
    """A job taken out of use, instead of deleted: its history stays."""

    API = "/api/regular_jobs/v1"

    @classmethod
    def setUpTestData(cls):
        cls.alice = make_user("alice")
        cls.home = Home.objects.create(name="Flat")
        Membership.objects.create(user=cls.alice, home=cls.home, home_access=HomeAccess.EDIT)

    def setUp(self):
        self.client = ApiClient(self.alice)
        self.job = RegularJobDefinition.objects.create(
            home=self.home, name="Bins", value_min=5, value_max=5, value_default=5,
            rules=Ruleset(rules=[RuleDelay(weeks=1)]).model_dump(mode="json"),
        )
        self.job.adjust()
        self.job.claim(self.alice)  # some history

    def listed(self, **params):
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return {j["name"]: j for j in self.client.get(f"{self.API}/definitions?{query}").json()}

    def test_deactivate_keeps_the_history(self):
        self.assertIsNotNone(RegularJobDefinition.objects.get(id=self.job.id).next_assigned_to)
        response = self.client.post(f"{self.API}/definitions/{self.job.id}/deactivate")
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertFalse(response.json()["active"])
        self.assertIsNone(response.json()["next_assigned_to"])  # no longer assigned
        self.assertNotIn("Bins", self.listed())
        self.assertFalse(self.listed(include_inactive="true")["Bins"]["active"])
        # Its completion, and the points it earned, are still there.
        self.assertEqual(self.job.instances.count(), 1)
        stats = self.client.get(f"{self.API}/statistics?home_id={self.home.id}&days=7").json()
        self.assertEqual(sum(stats["users"][0]["daily_scores"]), 5)
        upkeep = self.client.get(f"{self.API}/upkeep?home_id={self.home.id}&days=7").json()
        self.assertEqual((upkeep["ideal_per_week"], sum(upkeep["daily_points"])), (0, 5))
        # Can't be done, snoozed or rescheduled while deactivated.
        self.assertEqual(self.client.post_json(f"{self.API}/definitions/{self.job.id}/instances").status_code, 400)
        self.assertEqual(
            self.client.post(f"{self.API}/definitions/{self.job.id}/snooze?new_date=2027-01-09").status_code, 400
        )
        job = RegularJobDefinition.objects.get(id=self.job.id)
        job.adjust()
        self.assertIsNone(RegularJobDefinition.objects.get(id=self.job.id).next_assigned_to)

    def test_reactivate(self):
        self.client.post(f"{self.API}/definitions/{self.job.id}/deactivate")
        response = self.client.post(f"{self.API}/definitions/{self.job.id}/reactivate")
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertTrue(response.json()["active"])
        self.assertEqual(response.json()["next_assigned_to"], self.alice.id)  # assigned again
        self.assertIn("Bins", self.listed())
        self.assertEqual(self.client.post_json(f"{self.API}/definitions/{self.job.id}/instances").status_code, 200)

    def test_a_deactivated_prerequisite_isnt_waited_for(self):
        first = self.client.post_json(f"{self.API}/one_off_jobs?home_id={self.home.id}", {"name": "Buy paint"}).json()
        second = self.client.post_json(
            f"{self.API}/one_off_jobs?home_id={self.home.id}", {"name": "Paint", "blocked_by": first["id"]}
        ).json()
        self.assertEqual(second["waiting_for"], first["id"])
        self.client.post(f"{self.API}/definitions/{first['id']}/deactivate")
        self.assertIsNone(self.listed()["Paint"]["waiting_for"])
        # And a new job can't be set to wait for it.
        response = self.client.post_json(
            f"{self.API}/one_off_jobs?home_id={self.home.id}", {"name": "Varnish", "blocked_by": first["id"]}
        )
        self.assertEqual(response.status_code, 400)

    def test_a_one_off_keeps_its_dates(self):
        job = self.client.post_json(
            f"{self.API}/one_off_jobs?home_id={self.home.id}", {"name": "Loft", "due_date": "2027-03-05"}
        ).json()
        deactivated = self.client.post(f"{self.API}/definitions/{job['id']}/deactivate").json()
        self.assertEqual(deactivated["next_assigned_due_date"], "2027-03-05T23:59:00Z")
        reactivated = self.client.post(f"{self.API}/definitions/{job['id']}/reactivate").json()
        self.assertEqual(reactivated["next_assigned_due_date"], "2027-03-05T23:59:00Z")

    def test_only_your_homes(self):
        stranger = make_user("stranger")
        response = ApiClient(stranger).post(f"{self.API}/definitions/{self.job.id}/deactivate")
        self.assertEqual(response.status_code, 404)


class PaceTests(TestCase):
    """How often a job was done, against how often its rules intended."""

    def pace(self, rules, done, since, until):
        from domovoy.apps.regular_job.cycle import pace

        return pace(Ruleset(rules=rules), done, since, until)

    @staticmethod
    def every(days, start, until):
        out, day = [], start
        while day <= until:
            out.append(day)
            day += timedelta(days=days)
        return out

    def test_against_the_schedule(self):
        since, until = date(2025, 1, 6), date(2026, 1, 5)  # 52 weeks
        weekly = [RuleDelay(weeks=1)]
        on_time = self.pace(weekly, self.every(7, since, until), since, until)
        self.assertEqual((on_time["intended"], on_time["done"], on_time["ratio"]), (52, 52, 1))
        fortnightly = self.pace(weekly, self.every(14, since, until), since, until)
        self.assertEqual((fortnightly["done"], fortnightly["ratio"]), (26, 2))
        # Every 2 days, done daily: twice as often.
        daily = self.pace([RuleDelay(days=2)], self.every(1, since, until), since, until)
        self.assertAlmostEqual(daily["ratio"], 0.5, places=2)

    def test_seasons_dont_count_against_it(self):
        summer = [RuleDelay(weeks=1), RuleCalendar(query=CalendarQuery.MONTH_NAME, match=["June", "July", "August"])]
        since, until = date(2025, 1, 1), date(2025, 12, 31)
        weekly = self.every(7, date(2025, 6, 1), date(2025, 8, 31))
        result = self.pace(summer, weekly, since, until)
        # Only expected in summer: 14 Sundays from 1 June to 31 August.
        self.assertEqual((result["intended"], result["done"], result["ratio"]), (14, 14, 1))
        fortnightly = self.pace(summer, self.every(14, date(2025, 6, 1), date(2025, 8, 31)), since, until)
        self.assertEqual(fortnightly["ratio"], 2)

    def test_not_done_at_all(self):
        since, until = date(2025, 1, 6), date(2026, 1, 5)
        result = self.pace([RuleDelay(weeks=1)], [], since, until)
        self.assertEqual((result["intended"], result["done"], result["ratio"]), (52, 0, None))

    def test_needs_rules(self):
        since, until = date(2025, 1, 6), date(2026, 1, 5)
        self.assertIsNone(self.pace([], self.every(7, since, until), since, until))

    def test_api(self):
        alice = make_user("alice")
        home = Home.objects.create(name="Flat")
        Membership.objects.create(user=alice, home=home)
        weekly = Ruleset(rules=[RuleDelay(weeks=1)]).model_dump(mode="json")

        def job(name, rules=weekly):
            return RegularJobDefinition.objects.create(
                home=home, name=name, value_min=1, value_max=1, value_default=1, rules=rules
            )

        def done(job, days_ago):
            RegularJobInstance.objects.create(
                job=job, value=1, completed_by=alice, completed_at=timezone.now() - timedelta(days=days_ago)
            )

        new = job("Bins")  # new: first done 8 weeks ago, fortnightly since
        for weeks_ago in (8, 6, 4, 2, 0):
            done(new, 7 * weeks_ago)
        forgotten = job("Gutters")  # done long ago, not in the last year
        done(forgotten, 500)
        steady = job("Steady")  # done every week for over a year
        for days_ago in range(0, 400, 7):
            done(steady, days_ago)
        never = job("Never")  # never done
        shelf = job("Shelf", rules={})  # no rules: counts, but no schedule to keep to
        done(shelf, 10)

        response = ApiClient(alice).get(f"/api/regular_jobs/v1/pace?home_id={home.id}")
        self.assertEqual(response.status_code, 200, response.content[:300])
        paces = {p["job_id"]: p for p in response.json()}
        self.assertEqual(set(paces), {new.id, forgotten.id, never.id, shelf.id, steady.id})
        # Its year's count is the same days the schedule comparison counts.
        self.assertEqual(paces[steady.id]["done_365"], paces[steady.id]["done"])
        self.assertEqual((paces[new.id]["intended"], paces[new.id]["done"], paces[new.id]["ratio"]), (8, 4, 2))
        counts = lambda p: (p["done_30"], p["done_90"], p["done_365"], p["done_all"])  # noqa: E731
        self.assertEqual(counts(paces[new.id]), (3, 5, 5, 5))  # 0, 2 and 4 weeks ago in the last 30 days
        self.assertEqual(counts(paces[forgotten.id]), (0, 0, 0, 1))
        self.assertEqual(counts(paces[never.id]), (0, 0, 0, 0))
        self.assertEqual(counts(paces[shelf.id]), (1, 1, 1, 1))
        for job_id in (never.id, shelf.id):
            self.assertEqual(
                [paces[job_id][k] for k in ("since", "intended", "done", "ratio")], [None] * 4
            )
        self.assertEqual((paces[forgotten.id]["done"], paces[forgotten.id]["ratio"]), (0, None))
        self.assertGreaterEqual(paces[forgotten.id]["intended"], 52)
        stranger = make_user("stranger")
        self.assertEqual(
            ApiClient(stranger).get(f"/api/regular_jobs/v1/pace?home_id={home.id}").status_code, 404
        )
