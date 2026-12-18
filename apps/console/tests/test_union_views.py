"""Proprietors' unions on the web: SkulGen staff set a union up; the union's
own administrator - who is not staff and belongs to no school - decides which
schools are members, and sees nothing else."""

import re
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from apps.console.models import SignInLock

from apps.staff.tests.helpers import StaffTestCase
from apps.students.models import GuardianLink, Student
from apps.transferverify import associations, network, services
from apps.transferverify.models import (
    AssociationAdministrator,
    SchoolAssociationMembership,
    SchoolProprietorAssociation,
)

User = get_user_model()
PASSWORD = "a-long-test-password-1"


class UnionSetupByStaffTests(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.staff = User.objects.create_user("ops-union@skulgen.com", PASSWORD, is_staff=True)
        self.url = reverse("console:unions")

    def test_only_skulgen_staff_reach_the_setup_page(self):
        self.client.force_login(self.owner.user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response.url)

    def test_staff_create_a_union_and_name_a_new_administrator_with_a_one_time_password(self):
        self.client.force_login(self.staff)
        self.client.post(self.url, {"action": "create", "name": "Kaduna Private Schools Association",
                                    "geographic_scope": "Kaduna State"})
        union = SchoolProprietorAssociation.objects.get(name="Kaduna Private Schools Association")
        self.assertEqual(union.status, "active")

        page = self.client.post(self.url, {"action": "add_admin", "association_id": union.id,
                                           "email": "Secretary@Union.ng", "full_name": "Union Secretary"}, follow=True)
        secretary = User.objects.get(email="secretary@union.ng")
        self.assertFalse(secretary.is_staff)
        self.assertTrue(secretary.must_change_password)
        self.assertTrue(AssociationAdministrator.objects.filter(association=union, user=secretary, is_active=True).exists())
        shown = re.search(r"shown only once\): ([\w-]+)", page.content.decode())
        self.assertIsNotNone(shown)
        self.assertTrue(secretary.check_password(shown.group(1)))
        # Not shown again on the next visit.
        self.assertNotIn("shown only once", self.client.get(self.url).content.decode())

    def test_an_existing_account_keeps_its_own_password_and_can_be_removed(self):
        self.client.force_login(self.staff)
        union = associations.create_association(name="Zaria Proprietors Union")
        before = self.other_owner.user.password
        page = self.client.post(self.url, {"action": "add_admin", "association_id": union.id,
                                           "email": self.other_owner.user.email}, follow=True)
        self.other_owner.user.refresh_from_db()
        self.assertEqual(self.other_owner.user.password, before)
        self.assertNotIn("shown only once", page.content.decode())
        link = AssociationAdministrator.objects.get(association=union, user=self.other_owner.user)

        self.client.post(self.url, {"action": "remove_admin", "association_id": union.id, "administrator_id": link.id})
        link.refresh_from_db()
        self.assertFalse(link.is_active)
        self.assertEqual(associations.administered_associations(self.other_owner.user), [])

    def test_staff_are_shown_the_unions_own_address_when_there_is_one(self):
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(self.url), "/console/union/login/")
        with self.settings(UNION_SITE_URL="https://union.skulgen.com"):
            page = self.client.get(self.url)
        self.assertContains(page, 'href="https://union.skulgen.com/"')
        self.assertNotContains(page, "/console/union/login/")

    def test_a_suspended_union_stops_taking_new_schools(self):
        self.client.force_login(self.staff)
        union = associations.create_association(name="Zaria Proprietors Union")
        self.client.post(self.url, {"action": "suspend", "association_id": union.id})
        union.refresh_from_db()
        self.assertEqual(union.status, "suspended")
        self.assertNotIn(union, associations.open_associations())

    def test_a_duplicate_name_or_bad_email_is_refused_plainly(self):
        self.client.force_login(self.staff)
        union = associations.create_association(name="Zaria Proprietors Union")
        page = self.client.post(self.url, {"action": "create", "name": "zaria proprietors union"}, follow=True)
        self.assertContains(page, "already exists")
        page = self.client.post(self.url, {"action": "add_admin", "association_id": union.id, "email": "nope"}, follow=True)
        self.assertContains(page, "valid email")
        self.assertEqual(SchoolProprietorAssociation.objects.count(), 1)


class UnionAdministratorTests(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.union = associations.create_association(name="Kaduna Private Schools Association")
        self.other_union = associations.create_association(name="Somebody Else's Union")
        link, self.temporary = associations.add_association_administrator(
            association_id=self.union.id, email="secretary@union.ng", full_name="Union Secretary"
        )
        self.secretary = link.user
        self.request_row = associations.request_to_join(membership=self.owner, association_id=str(self.union.id))
        self.detail = reverse("console:union_detail", args=[self.union.id])

    def _settled_in(self):
        """Signed in and past the temporary password."""
        self.secretary.must_change_password = False
        self.secretary.save(update_fields=["must_change_password"])
        self.client.force_login(self.secretary)

    def test_signing_in_with_the_temporary_password_forces_a_new_one_first(self):
        response = self.client.post(reverse("console:union_login"),
                                    {"username": "secretary@union.ng", "password": self.temporary})
        self.assertRedirects(response, reverse("console:union_home"), fetch_redirect_response=False)
        self.assertRedirects(self.client.get(self.detail), reverse("console:union_password"))

        self.client.post(reverse("console:union_password"), {
            "old_password": self.temporary, "new_password1": "My-own-union-pass-77", "new_password2": "My-own-union-pass-77",
        })
        self.secretary.refresh_from_db()
        self.assertFalse(self.secretary.must_change_password)
        self.assertTrue(self.secretary.check_password("My-own-union-pass-77"))
        self.assertEqual(self.client.get(self.detail).status_code, 200)

    def test_a_wrong_password_does_not_sign_in(self):
        response = self.client.post(reverse("console:union_login"), {"username": "secretary@union.ng", "password": "wrong"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "do not match")

    def _try(self, password, email="secretary@union.ng"):
        return self.client.post(reverse("console:union_login"), {"username": email, "password": password})

    def test_five_wrong_passwords_pause_the_email_and_then_even_the_right_one_is_refused(self):
        for _ in range(4):
            self.assertEqual(self._try("wrong").status_code, 200)
        fifth = self._try("wrong")
        self.assertEqual(fifth.status_code, 429)
        self.assertContains(fifth, "paused for", status_code=429)
        self.assertContains(fifth, "15 minutes", status_code=429)

        right = self._try(self.temporary)
        self.assertEqual(right.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_the_pause_ends_by_itself(self):
        for _ in range(5):
            self._try("wrong")
        SignInLock.objects.update(locked_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self._try(self.temporary).status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)

    def test_a_right_password_wipes_earlier_slips_and_old_slips_expire(self):
        for _ in range(4):
            self._try("wrong")
        self.assertEqual(self._try(self.temporary).status_code, 302)
        self.assertFalse(SignInLock.objects.exists())
        self.client.logout()

        for _ in range(4):
            self._try("wrong")
        SignInLock.objects.update(window_started_at=timezone.now() - timedelta(minutes=16))
        self.assertEqual(self._try("wrong").status_code, 200)  # a fresh count, not the fifth

    def test_the_pause_is_per_email_matches_any_spelling_and_treats_a_made_up_email_the_same(self):
        for _ in range(5):
            self._try("wrong", email="  Secretary@Union.NG ")
        self.assertEqual(self._try(self.temporary).status_code, 429)

        for _ in range(4):
            self.assertEqual(self._try("wrong", email="nobody@nowhere.ng").status_code, 200)
        self.assertEqual(self._try("wrong", email="nobody@nowhere.ng").status_code, 429)

        self.client.force_login(self.owner.user)  # somebody else is unaffected
        self.assertEqual(self.client.get(reverse("console:union_home")).status_code, 403)

    def test_a_visitor_is_sent_to_the_union_sign_in_not_the_staff_one(self):
        response = self.client.get(self.detail)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("console:union_login"), response.url)

    def test_one_union_goes_straight_to_its_page(self):
        self._settled_in()
        self.assertRedirects(self.client.get(reverse("console:union_home")), reverse("console:union_members", args=[self.union.id]))

    def test_the_administrator_approves_suspends_and_reinstates_a_school(self):
        self._settled_in()
        self.assertContains(self.client.get(self.detail), self.school.name)

        self.client.post(self.detail, {"action": "approve", "membership_id": self.request_row.id, "note": "Paid-up member"})
        self.request_row.refresh_from_db()
        self.assertEqual(self.request_row.status, "active")
        self.assertIn(str(self.union.id), associations.active_association_ids(self.school))

        self.client.post(self.detail, {"action": "suspend", "membership_id": self.request_row.id, "note": "Dues unpaid"})
        self.assertEqual(associations.active_association_ids(self.school), set())
        self.assertContains(self.client.get(self.detail), "Dues unpaid")

        self.client.post(self.detail, {"action": "reinstate", "membership_id": self.request_row.id})
        self.assertIn(str(self.union.id), associations.active_association_ids(self.school))

    def test_declining_a_request_leaves_the_school_out(self):
        self._settled_in()
        self.client.post(self.detail, {"action": "reject", "membership_id": self.request_row.id, "note": "Not a member"})
        self.request_row.refresh_from_db()
        self.assertEqual(self.request_row.status, "exited")
        self.assertEqual(associations.active_association_ids(self.school), set())

    def test_another_union_is_out_of_reach_and_so_is_the_staff_console(self):
        self._settled_in()
        other = reverse("console:union_detail", args=[self.other_union.id])
        self.assertEqual(self.client.get(other).status_code, 403)
        theirs = SchoolAssociationMembership.objects.create(
            association=self.other_union, school=self.other_school, requested_by=self.other_owner
        )
        # Even naming another union's request against the administrator's own union changes nothing.
        self.client.post(self.detail, {"action": "approve", "membership_id": theirs.id})
        theirs.refresh_from_db()
        self.assertEqual(theirs.status, "pending")
        for name in ("console:dashboard", "console:unions", "console:organizations"):
            self.assertIn("/admin/login/", self.client.get(reverse(name)).url)

    def test_an_account_that_administers_nothing_is_turned_away(self):
        self.client.force_login(self.owner.user)
        self.assertEqual(self.client.get(reverse("console:union_home")).status_code, 403)
        self.assertEqual(self.client.get(self.detail).status_code, 403)

    def test_a_removed_administrator_loses_the_page(self):
        self._settled_in()
        AssociationAdministrator.objects.filter(user=self.secretary).update(is_active=False)
        self.assertEqual(self.client.get(self.detail).status_code, 403)

    def test_the_page_shows_totals_only_never_a_child_a_family_or_who_published(self):
        for membership, row in ((self.owner, self.request_row),
                                (self.other_owner, associations.request_to_join(
                                    membership=self.other_owner, association_id=str(self.union.id)))):
            associations.approve_membership(user=self.secretary, association_id=str(self.union.id), membership_id=str(row.id))
        student = Student.objects.create(school=self.school, admission_number="ADM-7001", student_code="STU-7001",
                                         first_name="Chidera", surname="Okafor")
        GuardianLink.objects.create(student=student, name="Mrs Okafor", phone="08031234567", is_primary=True)
        item = services.classify(membership=self.owner, payload={
            "id": f"BDC-{student.id}", "studentId": str(student.id), "outstandingAmountMinor": 15000000,
            "reason": "Withdrew without financial clearance"})
        services.advance_status(membership=self.owner, external_id=item.external_id, status="bad_debt")
        services.publish_to_transferverify(membership=self.owner, external_id=item.external_id,
                                           reason="withdrew_without_clearance", association_ids=[str(self.union.id)])
        network.match_by_phone(membership=self.other_owner, phone="08031234567")

        overview = associations.association_overview(user=self.secretary, association_id=str(self.union.id))
        self.assertEqual((overview["open_cases"], overview["searches_30_days"]), (1, 1))

        self._settled_in()
        body = self.client.get(self.detail).content.decode()
        for private in ("Chidera", "Okafor", "08031234567", "150,000", "Withdrew"):
            self.assertNotIn(private, body)

    def test_signing_out_ends_the_session(self):
        self._settled_in()
        self.client.post(reverse("console:union_logout"))
        self.assertEqual(self.client.get(self.detail).status_code, 302)
