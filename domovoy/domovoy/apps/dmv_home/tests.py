from datetime import timedelta

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from domovoy.apps.dmv_home.models import HomeAccess, HomeInvite, Holiday, Home, Membership
from domovoy.testing import ApiClient, make_user


class HomeApiPermissionTests(TestCase):
    """A member only ever sees and changes their own homes and holidays."""

    @classmethod
    def setUpTestData(cls):
        cls.alice, cls.bob = make_user("alice"), make_user("bob")
        cls.home_a = Home.objects.create(name="Alice's home")
        cls.home_b = Home.objects.create(name="Bob's home")
        cls.alice_m = Membership.objects.create(user=cls.alice, home=cls.home_a, home_access=HomeAccess.EDIT)
        cls.bob_m = Membership.objects.create(user=cls.bob, home=cls.home_b, home_access=HomeAccess.EDIT)
        now = timezone.now()
        cls.bobs_holiday = Holiday.objects.create(
            membership=cls.bob_m, note="Bob away", from_date=now, to_date=now + timedelta(days=3)
        )

    def setUp(self):
        self.api = ApiClient(self.alice)

    def holiday(self, home, days_from, days_to):
        now = timezone.now()
        return self.api.post_json(
            "/api/homes/v1/holidays/",
            {
                "home_id": home.id,
                "note": "Away",
                "from_date": (now + timedelta(days=days_from)).isoformat(),
                "to_date": (now + timedelta(days=days_to)).isoformat(),
            },
        )

    def test_list_only_shows_own_homes(self):
        names = [h["name"] for h in self.api.get("/api/homes/v1/homes").json()]
        self.assertEqual(names, ["Alice's home"])

    def test_rename_checks_only_your_own_homes(self):
        other = Home.objects.create(name="Flat")
        Membership.objects.create(user=self.alice, home=other, home_access=HomeAccess.EDIT)
        rename = lambda name: self.api.patch_json(  # noqa: E731
            f"/api/homes/v1/homes/{self.home_a.id}", {"name": name}
        )
        self.assertEqual(rename("Bob's home").status_code, 200)
        self.assertEqual(rename("flat").status_code, 409)
        self.assertEqual(rename("Bob's home").status_code, 200)  # its own name

    def test_edit_own_home_but_not_anothers(self):
        own = self.api.patch_json(f"/api/homes/v1/homes/{self.home_a.id}", {"name": "Renamed"})
        other = self.api.patch_json(f"/api/homes/v1/homes/{self.home_b.id}", {"name": "Mine now"})
        self.assertEqual((own.status_code, other.status_code), (200, 403))
        self.home_a.refresh_from_db()
        self.home_b.refresh_from_db()
        self.assertEqual((self.home_a.name, self.home_b.name), ("Renamed", "Bob's home"))

    def test_holidays_are_private(self):
        self.assertEqual(self.api.get("/api/homes/v1/holidays").json(), [])
        response = self.api.delete(f"/api/homes/v1/holidays/{self.bobs_holiday.id}")
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Holiday.objects.filter(pk=self.bobs_holiday.pk).exists())

    def test_cannot_add_a_holiday_to_another_home(self):
        self.assertEqual(self.holiday(self.home_b, 1, 2).status_code, 404)
        self.assertFalse(self.bob_m.holiday_set.exclude(pk=self.bobs_holiday.pk).exists())

    def test_finished_holidays_are_not_listed(self):
        now = timezone.now()
        for days_ago in (10, 1):  # ended 10 days ago; ends 1 day from now
            Holiday.objects.create(
                membership=self.alice_m,
                note=f"{days_ago}",
                from_date=now - timedelta(days=days_ago + 3),
                to_date=now + timedelta(days=1) if days_ago == 1 else now - timedelta(days=days_ago),
            )
        notes = [h["note"] for h in self.api.get("/api/homes/v1/holidays").json()]
        self.assertEqual(notes, ["1"])

    def test_holiday_dates_are_validated(self):
        self.assertEqual(self.holiday(self.home_a, 3, 1).status_code, 400)
        self.assertEqual(self.holiday(self.home_a, -5, -2).status_code, 400)
        self.assertEqual(self.holiday(self.home_a, 1, 2).status_code, 200)
        self.assertEqual(len(self.api.get("/api/homes/v1/holidays").json()), 1)

    def test_create_home_limits(self):
        create = lambda name: self.api.post_json(  # noqa: E731
            "/api/homes/v1/homes", {"name": name, "description": ""}
        )
        # Another user's home name is free to use, and isn't revealed.
        self.assertEqual(create("Bob's home").status_code, 200)
        # One of your own is not, whatever the case.
        self.assertEqual(create("alice's HOME").status_code, 409)
        for i in range(3):
            self.assertEqual(create(f"Home {i}").status_code, 200)
        self.assertEqual(create("One too many").status_code, 403)
        self.assertEqual(self.alice.memberships.count(), 5)


class MembershipAccessTests(TestCase):
    """Access levels: who can change the home and its members' settings."""

    @classmethod
    def setUpTestData(cls):
        cls.alice, cls.bob, cls.carol = make_user("alice"), make_user("bob"), make_user("carol")
        cls.home = Home.objects.create(name="Flat")
        cls.alice_m = Membership.objects.create(user=cls.alice, home=cls.home, home_access=HomeAccess.EDIT)
        cls.bob_m = Membership.objects.create(user=cls.bob, home=cls.home)  # view

    def member(self, by, whom, **body):
        return ApiClient(by).patch_json(f"/api/homes/v1/homes/{self.home.id}/members/{whom.id}", body)

    def test_the_creator_gets_edit_access(self):
        ApiClient(self.carol).post_json("/api/homes/v1/homes", {"name": "Carol's", "description": ""})
        self.assertEqual(Membership.objects.get(user=self.carol).home_access, HomeAccess.EDIT)

    def test_view_access_cant_change_the_home(self):
        response = ApiClient(self.bob).patch_json(f"/api/homes/v1/homes/{self.home.id}", {"name": "Bob's"})
        self.assertEqual(response.status_code, 403)
        self.home.refresh_from_db()
        self.assertEqual(self.home.name, "Flat")

    def test_memberships_are_listed_with_their_settings(self):
        homes = ApiClient(self.bob).get("/api/homes/v1/homes").json()
        settings = {m["user"]["id"]: m for m in homes[0]["memberships"]}
        self.assertEqual(settings[self.alice.id]["home_access"], "edit")
        self.assertEqual(
            {k: settings[self.bob.id][k] for k in ("home_access", "job_assignment", "capacity_sharing")},
            {"home_access": "view", "job_assignment": True, "capacity_sharing": "load"},
        )

    def test_edit_access_changes_access_and_assignment(self):
        self.assertEqual(self.member(self.bob, self.bob, home_access="edit").status_code, 403)
        self.assertEqual(self.member(self.bob, self.bob, job_assignment=False).status_code, 403)
        response = self.member(self.alice, self.bob, home_access="edit", job_assignment=False)
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.bob_m.refresh_from_db()
        self.assertEqual((self.bob_m.home_access, self.bob_m.job_assignment), ("edit", False))

    def test_a_home_keeps_someone_with_edit_access(self):
        self.assertEqual(self.member(self.alice, self.alice, home_access="view").status_code, 400)
        self.member(self.alice, self.bob, home_access="edit")
        self.assertEqual(self.member(self.alice, self.alice, home_access="view").status_code, 200)
        self.assertEqual(self.member(self.bob, self.bob, home_access="view").status_code, 400)

    def test_only_the_member_changes_what_they_share(self):
        self.assertEqual(self.member(self.alice, self.bob, capacity_sharing="read").status_code, 403)
        response = self.member(self.bob, self.bob, capacity_sharing="write")  # with view access
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(response.json()["capacity_sharing"], "write")

    def test_other_homes_members_are_not_found(self):
        stranger = make_user("dave")
        self.assertEqual(self.member(stranger, self.bob, capacity_sharing="read").status_code, 404)
        self.assertEqual(self.member(self.alice, self.carol, home_access="edit").status_code, 404)


class InviteTests(TestCase):
    """Joining a home with an invite link, leaving it and removing members."""

    @classmethod
    def setUpTestData(cls):
        cls.alice, cls.bob, cls.carol = make_user("alice"), make_user("bob"), make_user("carol")
        cls.home = Home.objects.create(name="Flat")
        Membership.objects.create(user=cls.alice, home=cls.home, home_access=HomeAccess.EDIT)
        Membership.objects.create(user=cls.bob, home=cls.home)  # view

    def invite(self, by=None, **settings):
        return ApiClient(by or self.alice).post_json(
            f"/api/homes/v1/homes/{self.home.id}/invites", settings
        )

    def accept(self, token, user=None, sharing="load"):
        return ApiClient(user or self.carol).post_json(
            f"/api/homes/v1/invites/{token}/accept", {"capacity_sharing": sharing}
        )

    def test_join_with_the_invites_settings(self):
        response = self.invite(home_access="edit", job_assignment=False, capacity_sharing="read")
        self.assertEqual(response.status_code, 200, response.content[:300])
        token = response.json()["token"]
        preview = ApiClient(self.carol).get(f"/api/homes/v1/invites/{token}").json()
        self.assertEqual(
            {k: preview[k] for k in ("home_name", "invited_by", "home_access", "capacity_sharing")},
            {"home_name": "Flat", "invited_by": "Alice", "home_access": "edit", "capacity_sharing": "read"},
        )
        self.assertFalse(preview["already_member"])
        self.assertEqual(self.accept(token, sharing="read").json()["id"], self.home.id)
        joined = Membership.objects.get(user=self.carol, home=self.home)
        self.assertEqual(
            (joined.home_access, joined.job_assignment, joined.capacity_sharing),
            ("edit", False, "read"),
        )

    def test_share_less_than_asked_but_not_more(self):
        token = self.invite(capacity_sharing="read").json()["token"]
        self.assertEqual(self.accept(token, sharing="write").status_code, 400)
        self.assertEqual(self.accept(token, sharing="load").status_code, 200)
        self.assertEqual(Membership.objects.get(user=self.carol).capacity_sharing, "load")

    def test_works_once(self):
        token = self.invite().json()["token"]
        self.assertEqual(self.accept(token).status_code, 200)
        self.assertEqual(self.accept(token, user=make_user("dave")).status_code, 404)

    def test_expired_and_withdrawn_invites_dont_work(self):
        expired = self.invite().json()
        HomeInvite.objects.filter(id=expired["id"]).update(expires_at=timezone.now())
        self.assertEqual(self.accept(expired["token"]).status_code, 404)
        withdrawn = self.invite().json()
        url = f"/api/homes/v1/homes/{self.home.id}/invites"
        self.assertEqual([i["id"] for i in ApiClient(self.alice).get(url).json()], [withdrawn["id"]])
        self.assertEqual(ApiClient(self.alice).delete(f"{url}/{withdrawn['id']}").status_code, 200)
        self.assertEqual(self.accept(withdrawn["token"]).status_code, 404)
        self.assertEqual(ApiClient(self.alice).get(url).json(), [])

    def test_only_edit_access_invites(self):
        self.assertEqual(self.invite(by=self.bob).status_code, 403)
        url = f"/api/homes/v1/homes/{self.home.id}/invites"
        self.assertEqual(ApiClient(self.bob).get(url).status_code, 403)
        self.assertEqual(ApiClient(self.carol).get(url).status_code, 404)

    def test_the_token_isnt_stored(self):
        token = self.invite().json()["token"]
        self.assertFalse(HomeInvite.objects.filter(token_hash=token).exists())
        self.assertNotIn(token, str(list(HomeInvite.objects.values())))

    def test_members_cant_join_twice_or_beyond_the_cap(self):
        token = self.invite().json()["token"]
        self.assertEqual(self.accept(token, user=self.bob).status_code, 409)
        for i in range(5):
            Membership.objects.create(user=self.carol, home=Home.objects.create(name=f"H{i}"))
        self.assertEqual(self.accept(token).status_code, 403)

    def leave(self, by, whom):
        return ApiClient(by).delete(f"/api/homes/v1/homes/{self.home.id}/members/{whom.id}")

    def test_leave_and_remove(self):
        carol_m = Membership.objects.create(user=self.carol, home=self.home)
        self.assertEqual(self.leave(self.bob, self.carol).status_code, 403)  # view access
        self.assertEqual(self.leave(self.bob, self.bob).status_code, 200)  # leaving
        self.assertEqual(self.leave(self.alice, self.carol).status_code, 200)  # removing
        self.assertFalse(Membership.objects.filter(id=carol_m.id).exists())
        # Alice is now alone: the home can't be left empty.
        self.assertEqual(self.leave(self.alice, self.alice).status_code, 400)

    def test_the_last_editor_cant_leave(self):
        self.assertEqual(self.leave(self.alice, self.alice).status_code, 400)
        Membership.objects.filter(user=self.bob).update(home_access=HomeAccess.EDIT)
        self.assertEqual(self.leave(self.alice, self.alice).status_code, 200)


class MembershipAccessMigrationTests(TransactionTestCase):
    """Migration 0005 gives existing members edit access, as everyone had
    before access levels."""

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_existing_members_can_edit(self):
        apps = self.migrate([("dmv_home", "0004_home_name_not_unique"), ("dmv_user", "0001_initial")])
        User = apps.get_model("dmv_user", "DmvUser")
        home = apps.get_model("dmv_home", "Home").objects.create(name="Old")
        user = User.objects.create(username="old@example.com", email="old@example.com")
        apps.get_model("dmv_home", "Membership").objects.create(user=user, home=home)

        apps = self.migrate([("dmv_home", "0005_membership_access")])
        membership = apps.get_model("dmv_home", "Membership").objects.get()
        self.assertEqual(
            (membership.home_access, membership.job_assignment, membership.capacity_sharing),
            ("edit", True, "load"),
        )


class HolidayBrowsingTests(TestCase):
    """Past holidays on request, a holiday shown through its last day, and edits."""

    @classmethod
    def setUpTestData(cls):
        cls.alice, cls.bob = make_user("alice"), make_user("bob")
        home = Home.objects.create(name="Flat")
        cls.alice_m = Membership.objects.create(user=cls.alice, home=home)
        cls.bob_m = Membership.objects.create(user=cls.bob, home=home)
        today = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
        cls.past = Holiday.objects.create(
            membership=cls.alice_m, note="Past",
            from_date=today - timedelta(days=20), to_date=today - timedelta(days=15),
        )
        # Stored as midnight at the start of its last day, as the date picker sends it.
        cls.ends_today = Holiday.objects.create(
            membership=cls.alice_m, note="Ends today",
            from_date=today - timedelta(days=2), to_date=today,
        )
        cls.bobs = Holiday.objects.create(
            membership=cls.bob_m, note="Bob's",
            from_date=today + timedelta(days=1), to_date=today + timedelta(days=2),
        )

    def setUp(self):
        self.api = ApiClient(self.alice)

    def notes(self, query=""):
        return [h["note"] for h in self.api.get(f"/api/homes/v1/holidays{query}").json()]

    def test_a_holiday_is_listed_through_its_last_day(self):
        self.assertEqual(self.notes(), ["Ends today"])

    def test_include_past(self):
        self.assertEqual(self.notes("?include_past=true"), ["Past", "Ends today"])

    def edit(self, holiday, days_from, days_to, note="Edited"):
        today = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
        return self.api.patch_json(
            f"/api/homes/v1/holidays/{holiday.id}",
            {
                "note": note,
                "from_date": (today + timedelta(days=days_from)).isoformat(),
                "to_date": (today + timedelta(days=days_to)).isoformat(),
            },
        )

    def test_edit_own_holiday(self):
        response = self.edit(self.ends_today, 0, 3)
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(response.json()["note"], "Edited")
        self.ends_today.refresh_from_db()
        self.assertEqual(self.ends_today.note, "Edited")

    def test_edits_are_validated_and_private(self):
        self.assertEqual(self.edit(self.ends_today, 3, 1).status_code, 400)
        self.assertEqual(self.edit(self.past, -20, -15).status_code, 400)
        self.assertEqual(self.edit(self.bobs, 1, 2).status_code, 404)
        self.bobs.refresh_from_db()
        self.assertEqual(self.bobs.note, "Bob's")
