from datetime import date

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
        self.assertEqual(response.json()["updated_by_name"], "Bob")
        self.assertEqual(response.json()["created_by_name"], "Alice")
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

    def test_editing_a_pattern_keeps_variations_by_position(self):
        theatre = self.create(self.as_alice, self.secret, THEATRE)
        rehearsals = theatre["parts"][0]
        Occurrence.objects.filter(part_id=rehearsals["id"], index=2).update(offset_days=1)

        parts = [
            {**THEATRE[0], "id": rehearsals["id"], "start_date": "2027-04-06",
             "repeat": {"every": 1, "unit": "week", "count": 6}},
        ]
        response = self.as_alice.patch_json(
            f"/api/capacity/v1/commitments/{theatre['id']}", {"parts": parts}
        )
        self.assertEqual(response.status_code, 200, response.content)
        updated = response.json()
        # The performances were left out, so they're gone.
        self.assertEqual([p["name"] for p in updated["parts"]], ["Rehearsals"])
        occurrences = updated["parts"][0]["occurrences"]
        self.assertEqual(len(occurrences), 6)
        self.assertEqual(occurrences[2]["nominal_date"], "2027-04-20")
        self.assertEqual(occurrences[2]["start"], "2027-04-21")
        self.assertEqual(Occurrence.objects.filter(part_id=rehearsals["id"]).count(), 6)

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
