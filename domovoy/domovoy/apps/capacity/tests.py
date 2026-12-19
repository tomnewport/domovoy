from datetime import date
from unittest import mock

from django.test import SimpleTestCase, TestCase

from domovoy.apps.capacity.models import Commitment, Occurrence, Tag
from domovoy.apps.capacity.patterns import PatternError, nominal_dates
from domovoy.apps.capacity.shapes import Repeat
from domovoy.apps.dmv_home.models import CapacitySharing, Home, HomeAccess, Membership
from domovoy.testing import ApiClient, make_user

WEEKDAYS = [0, 1, 2, 3, 4]


def phase(days, morning, afternoon, evening, weekdays=None):
    shape = {"days": days, "load": {"morning": morning, "afternoon": afternoon, "evening": evening}}
    if weekdays is not None:
        shape["weekdays"] = weekdays
    return shape


# The design's examples (docs/CAPACITY.md, "The examples, modelled").
TRIAL = [
    {
        "name": "Trial",
        "start_date": "2027-03-01",  # a Monday
        "main": phase(14, 100, 100, 50, weekdays=WEEKDAYS),
        "preparation": phase(14, 50, 50, 50),
        "wrap_up": phase(2, 75, 75, 75),
    }
]
THEATRE = [
    {
        "name": "Rehearsals",
        "start_date": "2027-04-01",  # a Thursday
        "main": phase(1, 0, 0, 100),
        "preparation": phase(2, 50, 50, 50),
        "repeat": {"every": 1, "unit": "week", "count": 8},
    },
    {"name": "Performances", "start_date": "2027-06-01", "main": phase(6, 0, 0, 100)},
]
HOLIDAY = [
    {
        "name": "Away",
        "start_date": "2027-07-10",
        "main": phase(7, 100, 100, 100),
        "preparation": phase(1, 50, 50, 50),
        "wrap_up": phase(1, 50, 50, 50),
    }
]


class PlannerTestCase(TestCase):
    """Alice and Bob share a flat with the planner on. Alice also has a home
    of her own, and one with Carol."""

    @classmethod
    def setUpTestData(cls):
        cls.alice = make_user("alice")
        cls.bob = make_user("bob")
        cls.carol = make_user("carol")
        cls.flat = Home.objects.create(name="Flat", capacity_enabled=True)
        cls.alice_in_flat = Membership.objects.create(
            user=cls.alice, home=cls.flat, home_access=HomeAccess.EDIT
        )
        Membership.objects.create(user=cls.bob, home=cls.flat)  # view; shares load only
        cls.secret = Home.objects.create(name="Secret project", capacity_enabled=True)
        Membership.objects.create(user=cls.alice, home=cls.secret, home_access=HomeAccess.EDIT)
        cls.band = Home.objects.create(name="Band", capacity_enabled=True)
        Membership.objects.create(user=cls.alice, home=cls.band, home_access=HomeAccess.EDIT)
        Membership.objects.create(user=cls.carol, home=cls.band, home_access=HomeAccess.EDIT)

    def setUp(self):
        self.as_alice = ApiClient(self.alice)
        self.as_bob = ApiClient(self.bob)

    def create(self, client, home, parts, name="Commitment", **fields):
        response = client.post_json(
            "/api/capacity/v1/commitments",
            {"home_id": home.id, "name": name, "parts": parts, **fields},
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def load(self, client, start, end, *people):
        query = f"start={start}&end={end}" + "".join(f"&people={p.id}" for p in people)
        response = client.get(f"/api/capacity/v1/load?{query}")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    @staticmethod
    def days(person_load):
        """{date: (confirmed tuple, tentative tuple)}"""
        return {
            d["date"]: (
                tuple(d["confirmed"].values()),
                tuple(d["tentative"].values()),
            )
            for d in person_load["days"]
        }

    def share(self, level):
        self.alice_in_flat.capacity_sharing = level
        self.alice_in_flat.save()


class ExampleTests(PlannerTestCase):
    """The design's three examples, entered through the API."""

    def test_trial(self):
        trial = self.create(self.as_alice, self.secret, TRIAL, name="Trial")
        report = self.load(self.as_alice, "2027-02-15", "2027-03-21")
        days = {d: c for d, (c, _) in self.days(report["people"][0]).items()}

        # Preparation: the 14 days before, every day, 50% of every slot.
        self.assertEqual(days["2027-02-15"], (50, 50, 50))
        self.assertEqual(days["2027-02-28"], (50, 50, 50))
        # The trial: weekdays only.
        self.assertEqual(days["2027-03-01"], (100, 100, 50))
        self.assertEqual(days["2027-03-12"], (100, 100, 50))
        self.assertNotIn("2027-03-06", days)
        self.assertNotIn("2027-03-07", days)
        # Wrap-up: the 2 days after.
        self.assertEqual(days["2027-03-15"], (75, 75, 75))
        self.assertEqual(days["2027-03-16"], (75, 75, 75))
        self.assertNotIn("2027-03-17", days)

        weeks = {w["start"]: w for w in report["people"][0]["weeks"]}
        # Normal capacity is 100/100/50 on weekdays, nothing at weekends.
        self.assertEqual(weeks["2027-03-01"]["confirmed"], 100)
        self.assertFalse(weeks["2027-03-01"]["out_of_hours"])
        self.assertEqual(weeks["2027-02-22"]["confirmed"], 84)  # 7 × 150 of 1250
        self.assertTrue(weeks["2027-02-22"]["out_of_hours"])  # preparing at the weekend
        # Every weekday is at 60%; the first of them counts as the busiest.
        self.assertEqual(weeks["2027-02-22"]["busiest_day"], "2027-02-22")
        self.assertEqual(weeks["2027-02-22"]["busiest_day_confirmed"], 60)

        bars = {b["phase"]: (b["first"], b["last"]) for b in report["bars"]}
        self.assertEqual(
            bars,
            {
                "preparation": ("2027-02-15", "2027-02-28"),
                "main": ("2027-03-01", "2027-03-14"),
                "wrap_up": ("2027-03-15", "2027-03-16"),
            },
        )
        self.assertEqual(report["people"][0]["commitment_ids"], [trial["id"]])

    def test_theatre_production(self):
        production = self.create(self.as_alice, self.secret, THEATRE, name="Theatre")
        rehearsals = production["parts"][0]
        self.assertEqual(len(rehearsals["occurrences"]), 8)
        self.assertEqual(rehearsals["occurrences"][-1]["nominal_date"], "2027-05-20")

        report = self.load(self.as_alice, "2027-03-29", "2027-06-06")
        days = {d: c for d, (c, _) in self.days(report["people"][0]).items()}
        # Two days' preparation before each rehearsal, then the evening itself.
        self.assertEqual(days["2027-03-30"], (50, 50, 50))
        self.assertEqual(days["2027-03-31"], (50, 50, 50))
        self.assertEqual(days["2027-04-01"], (0, 0, 100))
        self.assertNotIn("2027-04-02", days)
        self.assertEqual(days["2027-05-20"], (0, 0, 100))
        self.assertNotIn("2027-05-25", days)  # no ninth rehearsal
        # The run: every evening.
        for day in range(1, 7):
            self.assertEqual(days[f"2027-06-0{day}"], (0, 0, 100))
        weeks = {w["start"]: w for w in report["people"][0]["weeks"]}
        self.assertTrue(weeks["2027-05-31"]["out_of_hours"])  # weekend performances

    def test_holiday(self):
        self.create(self.as_alice, self.secret, HOLIDAY, name="Holiday")
        report = self.load(self.as_alice, "2027-07-05", "2027-07-18")
        days = {d: c for d, (c, _) in self.days(report["people"][0]).items()}
        self.assertEqual(days["2027-07-09"], (50, 50, 50))  # packing
        for day in range(10, 17):
            self.assertEqual(days[f"2027-07-{day}"], (100, 100, 100))
        self.assertEqual(days["2027-07-17"], (50, 50, 50))  # unpacking
        self.assertEqual(len(days), 9)


class LoadTests(PlannerTestCase):
    def test_load_adds_up_across_homes_including_those_with_the_planner_off(self):
        self.create(self.as_alice, self.flat, HOLIDAY, name="Flat holiday")
        self.create(
            self.as_alice,
            self.secret,
            [{"name": "Work", "start_date": "2027-07-12", "main": phase(1, 50, 0, 0)}],
        )
        self.secret.capacity_enabled = False
        self.secret.save()

        alice, bob = self.load(self.as_alice, "2027-07-12", "2027-07-12", self.alice, self.bob)[
            "people"
        ]
        self.assertEqual(self.days(alice)["2027-07-12"][0], (150, 100, 100))
        # Bob gets the whole of the flat's commitment, and nothing of Alice's own.
        self.assertEqual(self.days(bob)["2027-07-12"][0], (100, 100, 100))

    def test_tentative_load_is_kept_apart(self):
        self.create(
            self.as_alice,
            self.secret,
            [{"name": "Maybe", "start_date": "2027-07-12", "main": phase(5, 50, 50, 0)}],
            status="tentative",
        )
        self.create(
            self.as_alice,
            self.secret,
            [{"name": "Sure", "start_date": "2027-07-12", "main": phase(5, 60, 60, 0)}],
        )
        person = self.load(self.as_alice, "2027-07-12", "2027-07-18")["people"][0]
        self.assertEqual(self.days(person)["2027-07-12"], ((60, 60, 0), (50, 50, 0)))
        week = person["weeks"][0]
        self.assertEqual(week["confirmed"], 48)  # 5 × 120 of 1250
        self.assertEqual(week["with_tentative"], 88)
        self.assertFalse(week["at_risk"])

    def test_a_week_over_capacity_only_with_tentative_work_is_at_risk(self):
        self.create(
            self.as_alice,
            self.secret,
            [{"name": "Sure", "start_date": "2027-07-12", "main": phase(5, 100, 100, 50)}],
        )
        self.create(
            self.as_alice,
            self.secret,
            [{"name": "Maybe", "start_date": "2027-07-12", "main": phase(1, 100, 0, 0)}],
            status="tentative",
        )
        week = self.load(self.as_alice, "2027-07-12", "2027-07-12")["people"][0]["weeks"][0]
        self.assertEqual((week["confirmed"], week["with_tentative"]), (100, 108))
        self.assertTrue(week["at_risk"])
        self.assertEqual(week["busiest_day"], "2027-07-12")
        self.assertEqual(
            (week["busiest_day_confirmed"], week["busiest_day_with_tentative"]), (100, 140)
        )

    def test_the_range_is_widened_to_whole_weeks(self):
        report = self.load(self.as_alice, "2027-07-14", "2027-07-20")
        self.assertEqual((report["start"], report["end"]), ("2027-07-12", "2027-07-25"))
        self.assertEqual(len(report["people"][0]["weeks"]), 2)

    def test_range_checks(self):
        for query in ("start=2027-07-14&end=2027-07-13", "start=2027-01-01&end=2031-01-01"):
            with self.subTest(query):
                response = self.as_alice.get(f"/api/capacity/v1/load?{query}")
                self.assertEqual(response.status_code, 400)

    def test_cancelled_and_moved_occurrences(self):
        theatre = self.create(self.as_alice, self.secret, THEATRE)
        part_id = theatre["parts"][0]["id"]
        Occurrence.objects.filter(part_id=part_id, index=0).update(cancelled=True)
        Occurrence.objects.filter(part_id=part_id, index=1).update(offset_days=1)
        days = self.days(self.load(self.as_alice, "2027-03-29", "2027-04-11")["people"][0])
        # The first rehearsal is cancelled, preparation included.
        self.assertNotIn("2027-03-30", days)
        self.assertNotIn("2027-04-01", days)
        # The second is a day late, and so is its preparation.
        self.assertEqual(days["2027-04-07"][0], (50, 50, 50))
        self.assertEqual(days["2027-04-08"][0], (50, 50, 50))
        self.assertEqual(days["2027-04-09"][0], (0, 0, 100))


class SharingTests(PlannerTestCase):
    """What Bob sees of Alice. Commitments in the flat are his too, so he
    always sees those; her others depend on what she shares in the flat."""

    def setUp(self):
        super().setUp()
        self.in_flat = self.create(self.as_alice, self.flat, HOLIDAY, name="Flat holiday")
        self.private = self.create(self.as_alice, self.secret, TRIAL, name="Private trial")
        self.with_carol = self.create(self.as_alice, self.band, THEATRE, name="Gig")

    def test_load_only(self):
        response = self.as_bob.get(
            f"/api/capacity/v1/load?start=2027-01-01&end=2027-12-31&people={self.alice.id}"
        )
        self.assertNotIn(b"Private trial", response.content)
        self.assertNotIn(b"Secret project", response.content)
        self.assertNotIn(b"Gig", response.content)
        report = response.json()
        alice = report["people"][0]
        self.assertEqual(alice["detail"], "load")
        # Her whole load counts...
        self.assertEqual(self.days(alice)["2027-03-01"][0], (100, 100, 50))
        self.assertEqual(self.days(alice)["2027-04-01"][0], (0, 0, 100))
        # ...but the only commitment shown is the flat's.
        self.assertEqual(alice["commitment_ids"], [self.in_flat["id"]])
        self.assertEqual([c["id"] for c in report["commitments"]], [self.in_flat["id"]])
        self.assertEqual({b["commitment_id"] for b in report["bars"]}, {self.in_flat["id"]})

        listed = self.as_bob.get(f"/api/capacity/v1/commitments?person={self.alice.id}").json()
        self.assertEqual([c["id"] for c in listed], [self.in_flat["id"]])
        private = self.as_bob.get(f"/api/capacity/v1/commitments/{self.private['id']}")
        self.assertEqual(private.status_code, 404)

    def test_read(self):
        self.share(CapacitySharing.READ)
        report = self.as_bob.get(
            f"/api/capacity/v1/load?start=2027-01-01&end=2027-12-31&people={self.alice.id}"
        ).json()
        self.assertEqual(report["people"][0]["detail"], "full")
        self.assertEqual(
            {c["id"]: c["home_name"] for c in report["commitments"]},
            {
                self.in_flat["id"]: "Flat",
                self.private["id"]: "Secret project",
                self.with_carol["id"]: "Band",
            },
        )
        private = self.as_bob.get(f"/api/capacity/v1/commitments/{self.private['id']}").json()
        self.assertFalse(private["can_change"])
        response = self.as_bob.patch_json(
            f"/api/capacity/v1/commitments/{self.private['id']}", {"name": "Mine now"}
        )
        self.assertEqual(response.status_code, 403)

    def test_write_changes_only_single_person_homes(self):
        self.share(CapacitySharing.WRITE)
        response = self.as_bob.patch_json(
            f"/api/capacity/v1/commitments/{self.private['id']}", {"status": "tentative"}
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["commitment"]["updated_by_name"], "Bob")
        self.assertEqual(response.json()["commitment"]["created_by_name"], "Alice")
        self.create(self.as_bob, self.secret, HOLIDAY, name="Booked for Alice")

        # The band's commitments involve Carol too.
        response = self.as_bob.patch_json(
            f"/api/capacity/v1/commitments/{self.with_carol['id']}", {"name": "Changed"}
        )
        self.assertEqual(response.status_code, 403)
        response = self.as_bob.post_json(
            "/api/capacity/v1/commitments",
            {"home_id": self.band.id, "name": "Extra gig", "parts": HOLIDAY},
        )
        self.assertEqual(response.status_code, 403)

    def test_the_highest_level_of_shared_homes_applies(self):
        other = Home.objects.create(name="Allotment")  # planner off
        Membership.objects.create(
            user=self.alice, home=other, capacity_sharing=CapacitySharing.READ
        )
        Membership.objects.create(user=self.bob, home=other)
        people = {p["user"]["id"]: p for p in self.as_bob.get("/api/capacity/v1/people").json()}
        self.assertEqual(people[self.alice.id]["sharing"], "read")
        self.assertEqual(people[self.alice.id]["detail"], "full")
        self.assertEqual(people[self.alice.id]["home_ids"], sorted([self.flat.id, other.id]))
        self.assertTrue(people[self.bob.id]["me"])

    def test_people_only_through_homes_with_the_planner_on(self):
        dave = make_user("dave")
        old = Home.objects.create(name="Old flat")
        Membership.objects.create(user=self.bob, home=old)
        Membership.objects.create(user=dave, home=old, capacity_sharing=CapacitySharing.READ)
        people = [p["user"]["id"] for p in self.as_bob.get("/api/capacity/v1/people").json()]
        self.assertCountEqual(people, [self.alice.id, self.bob.id])
        for stranger in (dave, self.carol):
            response = self.as_bob.get(
                f"/api/capacity/v1/load?start=2027-01-01&end=2027-01-07&people={stranger.id}"
            )
            self.assertEqual(response.status_code, 404)

    def test_view_access_can_see_but_not_change_the_homes_commitments(self):
        flat = self.as_bob.get(f"/api/capacity/v1/commitments/{self.in_flat['id']}").json()
        self.assertFalse(flat["can_change"])
        response = self.as_bob.patch_json(
            f"/api/capacity/v1/commitments/{self.in_flat['id']}", {"name": "Changed"}
        )
        self.assertEqual(response.status_code, 403)
        response = self.as_bob.delete(f"/api/capacity/v1/commitments/{self.in_flat['id']}")
        self.assertEqual(response.status_code, 403)
        response = self.as_bob.post_json(
            "/api/capacity/v1/commitments",
            {"home_id": self.flat.id, "name": "Extra", "parts": HOLIDAY},
        )
        self.assertEqual(response.status_code, 403)


class CommitmentTests(PlannerTestCase):
    def test_only_in_homes_with_the_planner_on(self):
        self.secret.capacity_enabled = False
        self.secret.save()
        response = self.as_alice.post_json(
            "/api/capacity/v1/commitments",
            {"home_id": self.secret.id, "name": "Work", "parts": HOLIDAY},
        )
        self.assertEqual(response.status_code, 400)

    def test_not_in_strangers_homes(self):
        stranger = Home.objects.create(name="Elsewhere", capacity_enabled=True)
        response = self.as_bob.post_json(
            "/api/capacity/v1/commitments",
            {"home_id": stranger.id, "name": "Work", "parts": HOLIDAY},
        )
        self.assertEqual(response.status_code, 404)

    def test_patterns_must_end_and_fit(self):
        for repeat in (
            {"every": 1, "unit": "week"},
            {"every": 1, "unit": "week", "count": 2, "until": "2027-08-01"},
            {"every": 1, "unit": "week", "until": "2027-01-01"},
            {"every": 1, "unit": "day", "count": 501},
            {"every": 1, "unit": "week", "until": "2030-01-01"},
        ):
            with self.subTest(repeat):
                response = self.as_alice.post_json(
                    "/api/capacity/v1/commitments",
                    {
                        "home_id": self.secret.id,
                        "name": "Work",
                        "parts": [
                            {
                                "name": "Weekly",
                                "start_date": "2027-03-01",
                                "main": phase(1, 100, 0, 0),
                                "repeat": repeat,
                            }
                        ],
                    },
                )
                self.assertEqual(response.status_code, 422, response.content)

    def test_parts_left_out_are_deleted(self):
        theatre = self.create(self.as_alice, self.secret, THEATRE)
        rehearsals = {**THEATRE[0], "id": theatre["parts"][0]["id"]}
        response = self.as_alice.patch_json(
            f"/api/capacity/v1/commitments/{theatre['id']}", {"parts": [rehearsals]}
        )
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()
        self.assertEqual(result["deleted_parts"], [theatre["parts"][1]["id"]])
        self.assertEqual([p["name"] for p in result["commitment"]["parts"]], ["Rehearsals"])
        self.assertEqual(Occurrence.objects.count(), 8)

    def test_parts_from_another_commitment_are_refused(self):
        first = self.create(self.as_alice, self.secret, HOLIDAY)
        second = self.create(self.as_alice, self.secret, HOLIDAY)
        response = self.as_alice.patch_json(
            f"/api/capacity/v1/commitments/{second['id']}",
            {"parts": [{**HOLIDAY[0], "id": first["parts"][0]["id"]}]},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Commitment.objects.get(id=first["id"]).parts.count(), 1)

    def test_tags_are_per_home_and_ignore_case(self):
        first = self.create(self.as_alice, self.secret, HOLIDAY, tags=["Legal", "legal "])
        second = self.create(self.as_alice, self.secret, HOLIDAY, tags=["LEGAL", "Travel"])
        self.create(self.as_alice, self.flat, HOLIDAY, tags=["legal"])
        self.assertEqual(first["tags"], ["Legal"])
        self.assertEqual(second["tags"], ["Legal", "Travel"])
        self.assertEqual(Tag.objects.filter(home=self.secret).count(), 2)
        self.assertEqual(Tag.objects.filter(home=self.flat).count(), 1)

    def test_delete(self):
        theatre = self.create(self.as_alice, self.secret, THEATRE)
        response = self.as_alice.delete(f"/api/capacity/v1/commitments/{theatre['id']}")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Occurrence.objects.exists())

    def test_switching_the_planner_needs_edit_access(self):
        response = self.as_bob.patch_json(
            f"/api/homes/v1/homes/{self.flat.id}", {"capacity_enabled": False}
        )
        self.assertEqual(response.status_code, 403)
        response = self.as_alice.patch_json(
            f"/api/homes/v1/homes/{self.flat.id}", {"capacity_enabled": False}
        )
        self.assertEqual(response.status_code, 200)
        self.flat.refresh_from_db()
        self.assertFalse(self.flat.capacity_enabled)


WEDNESDAYS = {
    "name": "Rehearsals",
    "start_date": "2027-05-05",  # a Wednesday
    "main": phase(1, 0, 0, 100),
    "repeat": {"every": 1, "unit": "week", "count": 4},  # 5, 12, 19 and 26 May
}


@mock.patch("domovoy.apps.capacity.api.v1.api.today_for", return_value=date(2027, 4, 15))
class PatternEditTests(PlannerTestCase):
    """Changing a pattern (docs/CAPACITY.md, "Editing patterns")."""

    def rehearsals(self, vary=None):
        """Weekly rehearsals; `vary` moves occurrences: {index: start}."""
        commitment = self.create(self.as_alice, self.secret, [WEDNESDAYS])
        part_id = commitment["parts"][0]["id"]
        for index, start in (vary or {}).items():
            response = self.as_alice.patch_json(
                f"/api/capacity/v1/parts/{part_id}/occurrences/{index}", {"start": start}
            )
            self.assertEqual(response.status_code, 200, response.content)
        return commitment["id"], part_id

    def edit(self, commitment_id, part_id, decisions=(), dry_run=False, **change):
        query = "?dry_run=true" if dry_run else ""
        return self.as_alice.patch_json(
            f"/api/capacity/v1/commitments/{commitment_id}{query}",
            {"parts": [{**WEDNESDAYS, "id": part_id, **change}], "decisions": list(decisions)},
        )

    @staticmethod
    def starts(result, part=0):
        return [o["start"] for o in result["commitment"]["parts"][part]["occurrences"]]

    def test_unvaried_occurrences_follow_the_pattern(self, _today):
        commitment_id, part_id = self.rehearsals()
        response = self.edit(commitment_id, part_id, start_date="2027-05-04")
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()
        self.assertEqual(result["plans"][0]["moved"], 4)
        self.assertEqual(result["plans"][0]["questions"], [])
        self.assertEqual(
            self.starts(result), ["2027-05-04", "2027-05-11", "2027-05-18", "2027-05-25"]
        )

    def test_wednesday_to_tuesday_asks_about_the_one_on_thursday(self, _today):
        commitment_id, part_id = self.rehearsals(vary={1: "2027-05-13"})

        response = self.edit(commitment_id, part_id, dry_run=True, start_date="2027-05-04")
        self.assertEqual(response.status_code, 200)
        plan = response.json()["plans"][0]
        self.assertEqual(plan["moved"], 3)
        [question] = plan["questions"]
        self.assertEqual(
            (question["index"], question["start"], question["answered"]),
            (1, "2027-05-13", False),
        )
        self.assertEqual(question["keep_variation"], "2027-05-12")  # Wednesday, +1 day
        self.assertEqual(question["keep_date"], "2027-05-13")  # Thursday
        self.assertEqual(question["follow_pattern"], "2027-05-11")  # Tuesday
        self.assertEqual(
            Occurrence.objects.get(part_id=part_id, index=0).nominal_date, date(2027, 5, 5)
        )  # a dry run saves nothing

        response = self.edit(commitment_id, part_id, start_date="2027-05-04")
        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json()["applied"])
        self.assertEqual(len(response.json()["plans"][0]["questions"]), 1)

    def test_each_choice(self, _today):
        for choice, extra, expected in (
            ("keep_variation", {}, "2027-05-12"),
            ("keep_date", {}, "2027-05-13"),
            ("follow_pattern", {}, "2027-05-11"),
            ("date", {"date": "2027-05-14"}, "2027-05-14"),
        ):
            with self.subTest(choice):
                commitment_id, part_id = self.rehearsals(vary={1: "2027-05-13"})
                response = self.edit(
                    commitment_id,
                    part_id,
                    decisions=[{"part_id": part_id, "index": 1, "choice": choice, **extra}],
                    start_date="2027-05-04",
                )
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(self.starts(response.json())[1], expected)
                self.assertEqual(self.starts(response.json())[2], "2027-05-18")

    def test_a_moved_start_matches_by_nearest_date(self, _today):
        commitment_id, part_id = self.rehearsals(vary={2: "2027-05-21"})
        # A week later: 12 May to 2 June.
        response = self.edit(commitment_id, part_id, start_date="2027-05-12")
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()
        plan = result["plans"][0]
        self.assertEqual((plan["added"], plan["removed"], plan["questions"]), (1, 1, []))
        # The varied one keeps its place: its date is still in the pattern.
        self.assertEqual(
            self.starts(result), ["2027-05-12", "2027-05-21", "2027-05-26", "2027-06-02"]
        )

    def test_a_shortened_series_asks_before_removing_varied_occurrences(self, _today):
        commitment_id, part_id = self.rehearsals(vary={3: "2027-05-27"})
        shorter = {"repeat": {"every": 1, "unit": "week", "count": 2}}
        response = self.edit(commitment_id, part_id, **shorter)
        self.assertEqual(response.status_code, 409)
        [question] = response.json()["plans"][0]["questions"]
        self.assertTrue(question["removed"])
        self.assertIsNone(question["keep_variation"])
        self.assertEqual(response.json()["plans"][0]["removed"], 2)

        response = self.edit(
            commitment_id,
            part_id,
            decisions=[{"part_id": part_id, "index": 3, "choice": "remove"}],
            **shorter,
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.starts(response.json()), ["2027-05-05", "2027-05-12"])

    def test_past_occurrences_stay_put(self, today):
        today.return_value = date(2027, 5, 20)  # 5, 12 and 19 May are past
        commitment_id, part_id = self.rehearsals(vary={3: "2027-05-27"})
        response = self.edit(
            commitment_id,
            part_id,
            decisions=[{"part_id": part_id, "index": 3, "choice": "keep_date"}],
            start_date="2027-05-04",
            main=phase(1, 0, 0, 50),
        )
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()
        self.assertTrue(result["plans"][0]["split"])
        self.assertEqual(result["plans"][0]["kept"], 3)
        old, new = result["commitment"]["parts"]
        self.assertEqual(
            [o["start"] for o in old["occurrences"]], ["2027-05-05", "2027-05-12", "2027-05-19"]
        )
        self.assertEqual(old["main"]["load"]["evening"], 100)
        self.assertEqual(old["repeat"]["count"], 3)
        self.assertEqual(new["start_date"], "2027-05-25")
        self.assertEqual(new["repeat"]["count"], 1)
        self.assertEqual(new["main"]["load"]["evening"], 50)
        self.assertEqual([o["start"] for o in new["occurrences"]], ["2027-05-27"])
        # The same occurrence, carried over to the new part.
        self.assertEqual(Occurrence.objects.get(part_id=new["id"]).offset_days, 2)

    def test_a_rename_alone_does_not_split(self, today):
        today.return_value = date(2027, 5, 20)
        commitment_id, part_id = self.rehearsals()
        response = self.edit(commitment_id, part_id, name="Rehearsal")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()["plans"][0]["split"])
        self.assertEqual(len(response.json()["commitment"]["parts"]), 1)

    def test_one_occurrence(self, _today):
        commitment_id, part_id = self.rehearsals()
        url = f"/api/capacity/v1/parts/{part_id}/occurrences/1"
        response = self.as_alice.patch_json(url, {"length_override": 2, "cancelled": True})
        occurrence = response.json()["parts"][0]["occurrences"][1]
        self.assertEqual((occurrence["length_override"], occurrence["cancelled"]), (2, True))
        response = self.as_alice.patch_json(url, {"length_override": None, "cancelled": False})
        occurrence = response.json()["parts"][0]["occurrences"][1]
        self.assertEqual((occurrence["length_override"], occurrence["cancelled"]), (None, False))

        self.assertEqual(self.as_bob.patch_json(url, {"cancelled": True}).status_code, 404)
        self.share(CapacitySharing.READ)
        self.assertEqual(self.as_bob.patch_json(url, {"cancelled": True}).status_code, 403)


class PreviewTests(PlannerTestCase):
    def preview(self, client, **body):
        response = client.post_json(
            "/api/capacity/v1/preview", {"start": "2027-07-05", "end": "2027-07-18", **body}
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_a_new_commitment(self):
        result = self.preview(self.as_alice, home_id=self.flat.id, parts=HOLIDAY)
        self.assertFalse(Commitment.objects.exists())
        people = {p["user_id"]: p for p in result["people"]}
        self.assertEqual(set(people), {self.alice.id, self.bob.id})
        alice = people[self.alice.id]
        self.assertEqual(alice["before"], [])
        self.assertEqual(alice["after"][1]["date"], "2027-07-10")
        self.assertEqual(alice["after"][1]["confirmed"]["morning"], 100)
        self.assertEqual({b["phase"] for b in result["bars"]}, {"preparation", "main", "wrap_up"})
        self.assertEqual({b["commitment_id"] for b in result["bars"]}, {0})

    def test_changes_to_a_commitment(self):
        holiday = self.create(self.as_alice, self.secret, HOLIDAY)
        shorter = [{**HOLIDAY[0], "id": holiday["parts"][0]["id"], "main": phase(3, 100, 100, 100)}]
        result = self.preview(
            self.as_alice, commitment_id=holiday["id"], parts=shorter, status="tentative"
        )
        [alice] = result["people"]
        before = {d["date"]: d for d in alice["before"]}
        after = {d["date"]: d for d in alice["after"]}
        self.assertIn("2027-07-16", before)
        self.assertNotIn("2027-07-16", after)
        self.assertEqual(after["2027-07-12"]["tentative"]["morning"], 100)
        self.assertEqual(after["2027-07-12"]["confirmed"]["morning"], 0)
        self.assertEqual(Commitment.objects.get().status, "confirmed")

    def test_only_where_you_could_save(self):
        response = self.as_bob.post_json(
            "/api/capacity/v1/preview",
            {"home_id": self.flat.id, "parts": HOLIDAY, "start": "2027-07-05", "end": "2027-07-18"},
        )
        self.assertEqual(response.status_code, 403)

    def test_homes_you_can_add_to(self):
        names = [h["name"] for h in self.as_alice.get("/api/capacity/v1/homes").json()]
        self.assertEqual(names, ["Band", "Flat", "Secret project"])
        self.assertEqual(self.as_bob.get("/api/capacity/v1/homes").json(), [])
        self.share(CapacitySharing.WRITE)
        homes = self.as_bob.get("/api/capacity/v1/homes").json()
        self.assertEqual(homes, [{"id": self.secret.id, "name": "Secret project", "member_ids": [self.alice.id]}])


TRIAL_MILESTONES = [
    {
        "name": "Preparation check",
        "anchor": "preparation_start",
        "offset_days": 7,
        "part": 0,
    },
    {
        "name": "Preparation done",
        "anchor": "occurrence_start",
        "offset_days": -1,
        "part": 0,
    },
]
LINES_LEARNT = {
    "name": "Lines learnt",
    "anchor": "occurrence_start",
    "offset_days": -1,
    "part": 0,
    "per_occurrence": True,
}


@mock.patch(
    "domovoy.apps.capacity.api.v1.api.today_for", return_value=date(2027, 2, 20)
)
class MilestoneTests(PlannerTestCase):
    """Milestones (docs/CAPACITY.md): where they go, how they follow their
    occurrences, and reviewing them."""

    def milestones(self, client=None, **query):
        params = "&".join(f"{key}={value}" for key, value in query.items())
        response = (client or self.as_alice).get(
            f"/api/capacity/v1/milestones?{params}"
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def review(self, milestone_id, review, notes="", client=None):
        return (client or self.as_alice).post_json(
            f"/api/capacity/v1/milestones/{milestone_id}/review",
            {"review": review, "notes": notes},
        )

    def all_due(self, client=None):
        return {
            (m["name"], m["occurrence_index"]): m
            for m in self.milestones(client, due_before="2028-01-01")
        }

    def test_the_trial(self, _today):
        commitment = self.create(
            self.as_alice, self.secret, TRIAL, name="Trial", milestones=TRIAL_MILESTONES
        )
        part_id = commitment["parts"][0]["id"]
        self.assertEqual(
            [(d["name"], d["part_id"], d["date"]) for d in commitment["milestones"]],
            [("Preparation check", part_id, None), ("Preparation done", part_id, None)],
        )
        due = {name: m["due_date"] for (name, _), m in self.all_due().items()}
        # Preparation runs from 15 to 28 February; the trial starts on 1 March.
        self.assertEqual(
            due, {"Preparation check": "2027-02-22", "Preparation done": "2027-02-28"}
        )

    def test_the_theatre_production_one_per_rehearsal(self, _today):
        self.create(
            self.as_alice, self.band, THEATRE, name="Play", milestones=[LINES_LEARNT]
        )
        listed = self.milestones(due_before="2028-01-01")
        self.assertEqual(
            [m["due_date"] for m in listed],
            ["2027-03-31", "2027-04-07", "2027-04-14", "2027-04-21",
             "2027-04-28", "2027-05-05", "2027-05-12", "2027-05-19"],
        )  # fmt: skip
        self.assertEqual([m["occurrence_index"] for m in listed], list(range(8)))
        self.assertEqual({m["part_name"] for m in listed}, {"Rehearsals"})

    def test_other_anchors(self, _today):
        self.create(
            self.as_alice,
            self.band,
            THEATRE,
            name="Play",
            milestones=[
                {
                    "name": "Fee",
                    "anchor": "date",
                    "date": "2027-04-01",
                    "offset_days": 2,
                },
                {"name": "Last night", "anchor": "occurrence_end", "part": 1},
                {
                    "name": "Get in",
                    "anchor": "preparation_start",
                    "offset_days": -3,
                    "part": 1,
                },
                {
                    "name": "Debrief",
                    "anchor": "wrap_up_end",
                    "offset_days": 1,
                    "part": 1,
                },
                {"name": "First rehearsal", "anchor": "occurrence_start", "part": 0},
            ],
        )
        due = {name: m["due_date"] for (name, _), m in self.all_due().items()}
        self.assertEqual(
            due,
            {
                "Fee": "2027-04-03",
                "Last night": "2027-06-06",
                "Get in": "2027-05-29",  # no preparation: from the start
                "Debrief": "2027-06-07",  # no wrap-up: from the end
                "First rehearsal": "2027-04-01",  # once, for the first only
            },
        )

    def test_moving_an_occurrence_moves_its_milestone_and_keeps_the_review(
        self, _today
    ):
        commitment = self.create(
            self.as_alice, self.band, THEATRE, name="Play", milestones=[LINES_LEARNT]
        )
        part_id = commitment["parts"][0]["id"]
        third = self.all_due()[("Lines learnt", 2)]
        self.assertEqual(self.review(third["id"], "on_track").status_code, 200)

        url = f"/api/capacity/v1/parts/{part_id}/occurrences"
        self.as_alice.patch_json(
            f"{url}/2", {"start": "2027-04-16"}
        )  # Thursday to Friday
        self.as_alice.patch_json(f"{url}/3", {"cancelled": True})
        moved = self.all_due()
        self.assertEqual(
            (moved[("Lines learnt", 2)]["id"], moved[("Lines learnt", 2)]["due_date"]),
            (third["id"], "2027-04-15"),
        )
        self.assertEqual(moved[("Lines learnt", 2)]["review"], "on_track")
        self.assertNotIn(("Lines learnt", 3), moved)  # cancelled: nothing to review
        self.assertEqual(len(moved), 7)

    def test_moving_or_extending_a_part_moves_its_milestones(self, _today):
        milestones = [
            *TRIAL_MILESTONES,
            {"name": "Invoice", "anchor": "wrap_up_end", "part": 0},
        ]
        commitment = self.create(
            self.as_alice, self.secret, TRIAL, name="Trial", milestones=milestones
        )
        done = self.all_due()[("Preparation done", 0)]
        self.review(done["id"], "needs_change", notes="Witness statements late")

        part = {**TRIAL[0], "id": commitment["parts"][0]["id"]}
        moved = {
            **part,
            "start_date": "2027-03-08",
            "main": {**part["main"], "days": 21},
        }
        response = self.as_alice.patch_json(
            f"/api/capacity/v1/commitments/{commitment['id']}", {"parts": [moved]}
        )
        self.assertEqual(response.status_code, 200, response.content)
        due = self.all_due()
        self.assertEqual(
            {name: m["due_date"] for (name, _), m in due.items()},
            {
                "Preparation check": "2027-03-01",
                "Preparation done": "2027-03-07",
                "Invoice": "2027-03-30",  # 21 days from 8 March, then 2 of wrap-up
            },
        )
        kept = due[("Preparation done", 0)]
        self.assertEqual(kept["id"], done["id"])
        self.assertEqual(
            (kept["review"], kept["review_notes"]),
            ("needs_change", "Witness statements late"),
        )

    def test_a_split_keeps_past_milestones_and_their_reviews(self, today):
        today.return_value = date(2027, 5, 20)  # 5, 12 and 19 May are past
        commitment = self.create(
            self.as_alice,
            self.secret,
            [WEDNESDAYS],
            name="Rehearsals",
            milestones=[LINES_LEARNT],
        )
        part_id = commitment["parts"][0]["id"]
        due = self.all_due()
        self.review(due[("Lines learnt", 0)]["id"], "on_track")
        self.review(due[("Lines learnt", 3)]["id"], "needs_change")

        tuesdays = {**WEDNESDAYS, "id": part_id, "start_date": "2027-05-04"}
        response = self.as_alice.patch_json(
            f"/api/capacity/v1/commitments/{commitment['id']}", {"parts": [tuesdays]}
        )
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()["commitment"]
        old, new = result["parts"]
        self.assertEqual(
            sorted((d["part_id"], d["id"]) for d in result["milestones"]),
            sorted(
                [(old["id"], mock.ANY), (new["id"], commitment["milestones"][0]["id"])]
            ),
        )
        listed = self.load(self.as_alice, "2027-05-01", "2027-05-31")["milestones"]
        self.assertEqual(
            [(m["part_id"], m["due_date"], m["review"]) for m in listed],
            [
                (old["id"], "2027-05-04", "on_track"),
                (old["id"], "2027-05-11", "pending"),
                (old["id"], "2027-05-18", "pending"),
                (new["id"], "2027-05-24", "needs_change"),  # Tuesday 25 May, less a day
            ],
        )

    def test_editing_definitions(self, _today):
        commitment = self.create(
            self.as_alice, self.secret, TRIAL, name="Trial", milestones=TRIAL_MILESTONES
        )
        check, done = commitment["milestones"]
        url = f"/api/capacity/v1/commitments/{commitment['id']}"
        response = self.as_alice.patch_json(
            url,
            {
                "milestones": [
                    {**TRIAL_MILESTONES[0], "id": check["id"], "offset_days": 10},
                    {"name": "Skeleton argument", "anchor": "occurrence_start",
                     "offset_days": -7, "part": 0},
                ]
            },
        )  # fmt: skip
        self.assertEqual(response.status_code, 200, response.content)
        names = [d["name"] for d in response.json()["commitment"]["milestones"]]
        self.assertEqual(names, ["Preparation check", "Skeleton argument"])
        due = {name: m["due_date"] for (name, _), m in self.all_due().items()}
        self.assertEqual(
            due, {"Preparation check": "2027-02-25", "Skeleton argument": "2027-02-22"}
        )

        for body, status in (
            ({"milestones": [{**TRIAL_MILESTONES[0], "part": 1}]}, 400),  # no such part
            (
                {"milestones": [{**TRIAL_MILESTONES[0], "id": done["id"]}]},
                400,
            ),  # deleted
            ({"milestones": [{"name": "Fee", "anchor": "date"}]}, 422),  # no date
            (
                {"milestones": [{"name": "Fee", "anchor": "occurrence_start"}]},
                422,
            ),  # no part
        ):
            with self.subTest(body=body):
                self.assertEqual(
                    self.as_alice.patch_json(url, body).status_code, status
                )

    def test_review_list(self, today):
        today.return_value = date(2027, 2, 25)
        self.create(
            self.as_alice,
            self.secret,
            TRIAL,
            name="Trial",
            milestones=[
                *TRIAL_MILESTONES,
                {"name": "Fee", "anchor": "date", "date": "2027-04-01"},
            ],
        )
        listed = self.milestones()
        # Overdue first, then the next two weeks; the fee is further off.
        self.assertEqual(
            [(m["name"], m["due_date"]) for m in listed],
            [("Preparation check", "2027-02-22"), ("Preparation done", "2027-02-28")],
        )
        check, done = listed
        self.assertTrue(check["can_review"])

        self.review(check["id"], "on_track")  # reviewed, so no longer listed
        response = self.review(done["id"], "needs_change", notes="Bundle not agreed")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            (response.json()["review"], response.json()["reviewed_by_name"]),
            ("needs_change", self.alice.name_short),
        )
        self.assertEqual([m["name"] for m in self.milestones()], ["Preparation done"])

        undone = self.review(done["id"], "pending", notes="ignored").json()
        self.assertEqual(
            (undone["review_notes"], undone["reviewed_by_name"]), ("", None)
        )
        self.assertEqual(len(self.milestones(due_before="2027-04-01")), 2)

    def test_who_can_review(self, _today):
        in_flat = self.create(
            self.as_alice, self.flat, HOLIDAY, name="Holiday",
            milestones=[{"name": "Passports", "anchor": "occurrence_start",
                         "offset_days": -30, "part": 0}],
        )  # fmt: skip
        self.create(
            self.as_alice, self.secret, TRIAL, name="Trial", milestones=TRIAL_MILESTONES
        )
        trial_check = self.all_due()[("Preparation check", 0)]

        # Bob sees the flat's milestone (it's his too) but can only view the flat.
        [passports] = self.milestones(
            self.as_bob, person=self.alice.id, due_before="2028-01-01"
        )
        self.assertEqual(passports["commitment_id"], in_flat["id"])
        self.assertFalse(passports["can_review"])
        self.assertEqual(
            self.review(passports["id"], "on_track", client=self.as_bob).status_code,
            403,
        )
        # Alice shares her load only: her trial is hidden from him.
        self.assertEqual(
            self.review(trial_check["id"], "on_track", client=self.as_bob).status_code,
            404,
        )
        self.assertEqual(
            self.as_bob.get(
                f"/api/capacity/v1/milestones?person={self.carol.id}"
            ).status_code,
            404,
        )

    def test_load_lists_milestones_in_its_range(self, _today):
        self.create(
            self.as_alice, self.secret, TRIAL, name="Trial", milestones=TRIAL_MILESTONES
        )
        february = self.load(self.as_alice, "2027-02-22", "2027-02-28")["milestones"]
        self.assertEqual(
            [m["name"] for m in february], ["Preparation check", "Preparation done"]
        )
        self.assertEqual(
            self.load(self.as_alice, "2027-03-01", "2027-03-07")["milestones"], []
        )
        as_bob = self.load(self.as_bob, "2027-02-22", "2027-02-28", self.alice)
        self.assertEqual(as_bob["milestones"], [])  # load only


class TotalsTests(PlannerTestCase):
    """Hours by tag and phase (docs/CAPACITY.md, "Interface")."""

    def totals(self, client=None, **query):
        query = {"start": "2027-01-01", "end": "2027-12-31", **query}
        params = "&".join(f"{key}={value}" for key, value in query.items())
        response = (client or self.as_alice).get(f"/api/capacity/v1/totals?{params}")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    @staticmethod
    def rows(totals, period):
        """{(tag, phase): (confirmed, tentative)} in one period, where there's any."""
        i = totals["periods"].index(period)
        return {
            (r["tag"], r["phase"]): (r["confirmed"][i], r["tentative"][i])
            for r in totals["rows"]
            if r["confirmed"][i] or r["tentative"][i]
        }

    def test_hours_by_tag_and_phase(self):
        self.create(self.as_alice, self.secret, TRIAL, name="Trial", tags=["legal"])
        totals = self.totals()
        self.assertEqual(totals["periods"][:3], ["2027-01-01", "2027-02-01", "2027-03-01"])
        # Default slots are 5 hours. Preparation: 14 days at half of every slot.
        self.assertEqual(self.rows(totals, "2027-02-01"), {("legal", "preparation"): (105.0, 0)})
        # The trial: 10 weekdays at 5 + 5 + 2.5 hours; wrap-up, 2 days at 75%.
        self.assertEqual(
            self.rows(totals, "2027-03-01"),
            {("legal", "main"): (125.0, 0), ("legal", "wrap_up"): (22.5, 0)},
        )
        self.assertEqual(totals["confirmed"][2], 147.5)

    def test_hours_follow_the_persons_slot_times(self):
        self.alice.slot_times = {
            "morning": {"start": "09:00", "end": "12:00"},
            "afternoon": {"start": "13:00", "end": "18:00"},
            "evening": {"start": "18:00", "end": "23:00"},
        }
        self.alice.save()
        self.create(self.as_alice, self.secret, TRIAL, name="Trial", tags=["legal"])
        rows = self.rows(self.totals(), "2027-03-01")
        self.assertEqual(rows[("legal", "main")], (105.0, 0))  # 10 days at 3 + 5 + 2.5 hours

    def test_tags_merge_across_homes_and_untagged_work_has_a_row(self):
        self.create(self.as_alice, self.secret, TRIAL, name="Trial", tags=["legal"])
        self.create(
            self.as_alice,
            self.band,
            [{"name": "Advice", "start_date": "2027-03-01", "main": phase(1, 100, 0, 0)}],
            name="Advice",
            tags=["Legal", "music"],
            status="tentative",
        )
        self.create(self.as_alice, self.flat, HOLIDAY, name="Holiday")
        totals = self.totals()
        march = self.rows(totals, "2027-03-01")
        self.assertEqual(march[("Legal", "main")], (125.0, 5.0))  # both homes' "legal"
        self.assertEqual(march[("music", "main")], (0, 5.0))
        july = self.rows(totals, "2027-07-01")
        self.assertEqual(
            july,
            {(None, "preparation"): (7.5, 0), (None, "main"): (105.0, 0), (None, "wrap_up"): (7.5, 0)},
        )
        # The total counts the advice once, though it has two tags.
        i = totals["periods"].index("2027-03-01")
        self.assertEqual((totals["confirmed"][i], totals["tentative"][i]), (147.5, 5.0))
        self.assertEqual(self.as_alice.get("/api/capacity/v1/tags").json(), ["Legal", "music"])

        only = self.totals(tag="LEGAL")
        self.assertEqual({r["tag"] for r in only["rows"]}, {"Legal", "music"})
        self.assertEqual(only["confirmed"][only["periods"].index("2027-07-01")], 0)

    def test_periods(self):
        self.create(self.as_alice, self.secret, TRIAL, name="Trial")
        weeks = self.totals(start="2027-03-03", end="2027-03-10", group="week")
        self.assertEqual((weeks["start"], weeks["end"]), ("2027-03-01", "2027-03-14"))
        self.assertEqual(weeks["periods"], ["2027-03-01", "2027-03-08"])
        self.assertEqual(weeks["confirmed"], [62.5, 62.5])
        quarters = self.totals(group="quarter")
        self.assertEqual(quarters["periods"], ["2027-01-01", "2027-04-01", "2027-07-01", "2027-10-01"])
        self.assertEqual(quarters["confirmed"], [252.5, 0, 0, 0])
        years = self.totals(start="2026-12-31", end="2027-01-01", group="year")
        self.assertEqual(
            (years["start"], years["end"], years["periods"]),
            ("2026-01-01", "2027-12-31", ["2026-01-01", "2027-01-01"]),
        )

    def test_only_for_those_who_share_more_than_their_load(self):
        self.create(self.as_alice, self.secret, TRIAL, name="Trial", tags=["legal"])
        url = f"/api/capacity/v1/totals?start=2027-01-01&end=2027-12-31&person={self.alice.id}"
        self.assertEqual(self.as_bob.get(url).status_code, 403)
        self.assertEqual(self.as_bob.get(f"/api/capacity/v1/tags?person={self.alice.id}").status_code, 403)
        load = f"/api/capacity/v1/load?start=2027-03-01&end=2027-03-07&people={self.alice.id}"
        self.assertEqual(self.as_bob.get(f"{load}&tag=legal").status_code, 403)
        self.assertEqual(self.as_bob.get(load).status_code, 200)

        self.share(CapacitySharing.READ)
        totals = self.totals(self.as_bob, person=self.alice.id)
        self.assertEqual(self.rows(totals, "2027-03-01")[("legal", "main")], (125.0, 0))

    def test_load_by_tag(self):
        self.create(self.as_alice, self.secret, TRIAL, name="Trial", tags=["legal"])
        self.create(self.as_alice, self.flat, HOLIDAY, name="Holiday")
        legal = self.as_alice.get(
            "/api/capacity/v1/load?start=2027-01-01&end=2027-12-31&tag=Legal"
        ).json()
        days = self.days(legal["people"][0])
        self.assertIn("2027-03-01", days)
        self.assertNotIn("2027-07-12", days)
        self.assertEqual([c["name"] for c in legal["commitments"]], ["Trial"])

    def test_load_by_tag_lists_only_its_milestones(self):
        passports = {"name": "Passports", "anchor": "occurrence_start", "offset_days": -1, "part": 0}
        self.create(self.as_alice, self.secret, TRIAL, name="Trial", tags=["legal"], milestones=TRIAL_MILESTONES)
        self.create(self.as_alice, self.flat, HOLIDAY, name="Holiday", milestones=[passports])
        url = "/api/capacity/v1/load?start=2027-01-01&end=2027-12-31"
        self.assertEqual(len(self.as_alice.get(url).json()["milestones"]), 3)
        legal = self.as_alice.get(f"{url}&tag=legal").json()["milestones"]
        self.assertEqual([m["name"] for m in legal], ["Preparation check", "Preparation done"])


class FreeTimeTests(PlannerTestCase):
    """Shared free time (docs/CAPACITY.md, "Shared free time"). By default a
    weekday is 100% morning and afternoon and 50% evening; weekends 0."""

    def free(self, client, mode, *people, start="2027-03-01", end="2027-03-07"):
        query = f"start={start}&end={end}&mode={mode}" + "".join(f"&people={p.id}" for p in people)
        response = client.get(f"/api/capacity/v1/free?{query}")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    @staticmethod
    def day(free, date):
        [day] = [d for d in free["days"] if d["date"] == date]
        return {key: tuple(day[key].values()) for key in ("normal", "free", "maybe", "count")}

    def setUp(self):
        super().setUp()
        # Alice alone: the trial (100, 100, 50 on weekdays from 1 March).
        self.create(self.as_alice, self.secret, TRIAL, name="Private trial")
        # Both of them: a tentative morning on Tuesday 2 March.
        self.create(
            self.as_alice,
            self.flat,
            [{"name": "Viewing", "start_date": "2027-03-02", "main": phase(1, 50, 0, 0)}],
            name="Flat viewing",
            status="tentative",
        )

    def test_overlap_and_union(self):
        for client in (self.as_alice, self.as_bob):  # Bob sees Alice's load only
            with self.subTest(client=client):
                overlap = self.free(client, "overlap", self.alice, self.bob)
                self.assertEqual(overlap["people"], [self.alice.id, self.bob.id])
                # Monday: Alice is at the trial all day; Bob is free.
                self.assertEqual(
                    self.day(overlap, "2027-03-01"),
                    {"normal": (100, 100, 50), "free": (0, 0, 0), "maybe": (0, 0, 0), "count": (1, 1, 1)},
                )
                union = self.free(client, "union", self.alice, self.bob)
                self.assertEqual(
                    self.day(union, "2027-03-01"),
                    {"normal": (200, 200, 100), "free": (100, 100, 50), "maybe": (0, 0, 0), "count": (1, 1, 1)},
                )
                # Tuesday: the tentative viewing takes half of Bob's morning too.
                self.assertEqual(self.day(union, "2027-03-02")["free"], (50, 100, 50))
                self.assertEqual(self.day(union, "2027-03-02")["maybe"], (50, 0, 0))
                # Weekends: nobody normally works.
                self.assertEqual(self.day(union, "2027-03-06")["normal"], (0, 0, 0))
                self.assertEqual(union["weeks"][0]["free"], 12.0)  # 5 x 2.5 slots, less half a morning

    def test_overlap_finds_when_both_are_free(self):
        overlap = self.free(self.as_alice, "overlap", self.alice, self.bob, start="2027-03-15", end="2027-03-21")
        # The trial's wrap-up: 75% of each slot on 15 and 16 March.
        self.assertEqual(self.day(overlap, "2027-03-15")["free"], (25, 25, 0))
        self.assertEqual(self.day(overlap, "2027-03-17")["free"], (100, 100, 50))
        self.assertEqual(self.day(overlap, "2027-03-17")["count"], (2, 2, 2))

    def test_nothing_about_commitments(self):
        response = self.as_bob.get(
            "/api/capacity/v1/free?start=2027-01-01&end=2027-12-31&mode=union"
            f"&people={self.alice.id}&people={self.bob.id}"
        )
        self.assertEqual(response.status_code, 200)
        for word in (b"trial", b"Trial", b"Secret", b"commitment", b"Flat viewing"):
            self.assertNotIn(word, response.content)

    def test_only_people_you_can_see(self):
        response = self.as_bob.get(
            f"/api/capacity/v1/free?start=2027-03-01&end=2027-03-07&people={self.carol.id}"
        )
        self.assertEqual(response.status_code, 404)


class PatternTests(SimpleTestCase):
    def test_once(self):
        self.assertEqual(nominal_dates(date(2027, 1, 1), None), [date(2027, 1, 1)])

    def test_every_two_weeks_until(self):
        repeat = Repeat(every=2, unit="week", until=date(2027, 2, 12))
        self.assertEqual(
            nominal_dates(date(2027, 1, 1), repeat),
            [date(2027, 1, 1), date(2027, 1, 15), date(2027, 1, 29), date(2027, 2, 12)],
        )

    def test_daily_count(self):
        repeat = Repeat(every=3, unit="day", count=3)
        self.assertEqual(
            nominal_dates(date(2027, 1, 30), repeat),
            [date(2027, 1, 30), date(2027, 2, 2), date(2027, 2, 5)],
        )

    def test_too_long(self):
        with self.assertRaises(PatternError):
            nominal_dates(date(2027, 1, 1), Repeat(every=1, unit="day", until=date(2029, 1, 3)))
