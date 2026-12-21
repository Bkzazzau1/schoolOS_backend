from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import OrganizationSubscription, Plan, SubscriptionEvent, SubscriptionStatus
from apps.organizations.closure import (
    ClosureError,
    close_organization,
    close_school,
    reopen_organization,
    reopen_school,
)
from apps.organizations.models import Organization, OrganizationAuditEvent, OrganizationMembership, OrganizationRole
from apps.schools.models import Membership, Role, School

User = get_user_model()
PASSWORD = "a-long-test-password-1"
TOKEN_URL = "/api/v1/auth/token/"


class ClosureTestCase(TestCase):
    def setUp(self):
        self.operator = User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True)
        self.plan = Plan.objects.create(code="standard-closure-test", name="Standard")
        self.organization = Organization.objects.create(name="BrightGate Group", slug="brightgate-closure")
        self.subscription = OrganizationSubscription.objects.create(
            organization=self.organization, plan=self.plan, status=SubscriptionStatus.GRACE
        )
        self.school = School.objects.create(name="BrightGate Academy", slug="bga-closure", organization=self.organization)
        self.owner = User.objects.create_user("owner@brightgate.ng", PASSWORD)
        OrganizationMembership.objects.create(user=self.owner, organization=self.organization, role=OrganizationRole.OWNER)
        Membership.objects.create(user=self.owner, school=self.school, role=Role.PROPRIETOR)
        self.teacher = User.objects.create_user("teacher@brightgate.ng", PASSWORD)
        self.teacher_membership = Membership.objects.create(user=self.teacher, school=self.school, role=Role.TEACHER)

    def refresh(self):
        for row in (self.organization, self.school, self.subscription):
            row.refresh_from_db()


class ClosingAndReopeningTests(ClosureTestCase):
    def test_closing_the_last_school_closes_the_account_and_cancels_billing(self):
        closed_account = close_school(self.school, actor=self.operator, reason="Owner asked us to close it")
        self.assertTrue(closed_account)
        self.refresh()
        self.assertFalse(self.school.is_active)
        self.assertEqual(self.school.closed_reason, "Owner asked us to close it")
        self.assertEqual(self.school.closed_by, self.operator)
        self.assertFalse(self.organization.is_active)
        self.assertEqual(self.organization.closed_at, self.school.closed_at)
        self.assertEqual(self.organization.subscription_status_before_close, SubscriptionStatus.GRACE)
        self.assertEqual(self.subscription.status, SubscriptionStatus.CANCELLED)
        self.assertEqual(
            set(OrganizationAuditEvent.objects.values_list("action", flat=True)),
            {"school_closed", "organization_closed"},
        )

    def test_the_account_can_be_left_open_when_its_last_school_closes(self):
        self.assertFalse(close_school(self.school, actor=self.operator, reason="Duplicate", close_account_if_last=False))
        self.refresh()
        self.assertFalse(self.school.is_active)
        self.assertTrue(self.organization.is_active)
        self.assertEqual(self.subscription.status, SubscriptionStatus.GRACE)

    def test_closing_one_of_several_schools_leaves_the_account_alone(self):
        School.objects.create(name="BrightGate Annex", slug="bga-annex", organization=self.organization)
        self.assertFalse(close_school(self.school, actor=self.operator, reason="Branch shut"))
        self.refresh()
        self.assertTrue(self.organization.is_active)

    def test_a_reason_is_required_and_a_closed_school_cannot_be_closed_again(self):
        with self.assertRaises(ClosureError):
            close_school(self.school, actor=self.operator, reason="   ")
        close_school(self.school, actor=self.operator, reason="Fake sign-up", close_account_if_last=False)
        with self.assertRaises(ClosureError):
            close_school(self.school, actor=self.operator, reason="Again")

    def test_reopening_the_account_restores_its_schools_and_subscription_status(self):
        separately = School.objects.create(name="Old Annex", slug="bga-old", organization=self.organization)
        close_school(separately, actor=self.operator, reason="Shut earlier")
        close_organization(self.organization, actor=self.operator, reason="Unpaid since March")
        self.refresh()
        self.assertFalse(self.school.is_active)

        reopened = reopen_organization(self.organization, actor=self.operator)
        self.refresh()
        separately.refresh_from_db()
        self.assertEqual(reopened, [self.school])
        self.assertTrue(self.organization.is_active)
        self.assertIsNone(self.organization.closed_at)
        self.assertTrue(self.school.is_active)
        self.assertEqual(self.school.closed_reason, "")
        self.assertFalse(separately.is_active, "a school closed on its own before stays closed")
        self.assertEqual(self.subscription.status, SubscriptionStatus.GRACE)
        self.assertTrue(
            SubscriptionEvent.objects.filter(subscription=self.subscription, to_status=SubscriptionStatus.GRACE).exists()
        )

    def test_a_school_closed_on_its_own_in_the_same_instant_stays_closed(self):
        separately = School.objects.create(name="Old Annex", slug="bga-same-instant", organization=self.organization)
        moment = timezone.now()
        with mock.patch("apps.organizations.closure.timezone.now", return_value=moment):
            close_school(separately, actor=self.operator, reason="Shut on its own")
            close_organization(self.organization, actor=self.operator, reason="Unpaid")
        self.assertEqual(reopen_organization(self.organization, actor=self.operator), [self.school])
        separately.refresh_from_db()
        self.assertFalse(separately.is_active)

    def test_a_school_of_a_closed_account_is_reopened_through_the_account(self):
        close_school(self.school, actor=self.operator, reason="Closing")
        with self.assertRaises(ClosureError):
            reopen_school(self.school, actor=self.operator)

    def test_reopening_a_school_of_an_open_account(self):
        close_school(self.school, actor=self.operator, reason="Duplicate", close_account_if_last=False)
        reopen_school(self.school, actor=self.operator)
        self.refresh()
        self.assertTrue(self.school.is_active)
        self.assertIsNone(self.school.closed_at)
        self.assertTrue(OrganizationAuditEvent.objects.filter(action="school_reopened").exists())


class ClosedSchoolAccessTests(ClosureTestCase):
    def api(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_people_at_a_closed_school_are_told_it_was_closed(self):
        close_school(self.school, actor=self.operator, reason="Fake sign-up")
        pull = self.api(self.teacher).get("/api/v1/sync/pull/", {"school": str(self.school.id), "since": 0})
        self.assertEqual(pull.status_code, 403)
        self.assertIn("BrightGate Academy's SkulGen account has been closed", pull.json()["detail"])

    def test_signing_in_explains_the_closure_instead_of_opening_an_empty_account(self):
        close_school(self.school, actor=self.operator, reason="Fake sign-up")
        for email in ("teacher@brightgate.ng", "owner@brightgate.ng"):
            response = APIClient().post(TOKEN_URL, {"identifier": email, "password": PASSWORD}, format="json")
            self.assertEqual(response.status_code, 403, email)
            self.assertIn("has been closed", response.json()["detail"])
        wrong = APIClient().post(TOKEN_URL, {"identifier": "teacher@brightgate.ng", "password": "nope"}, format="json")
        self.assertEqual(wrong.json()["detail"], "The login ID or password is not correct.",
                         "a wrong password never learns the school was closed")

    def test_someone_with_another_open_school_still_signs_in(self):
        other = School.objects.create(name="Other School", slug="other-closure")
        Membership.objects.create(user=self.teacher, school=other, role=Role.TEACHER)
        close_school(self.school, actor=self.operator, reason="Fake sign-up")
        response = APIClient().post(TOKEN_URL, {"identifier": "teacher@brightgate.ng", "password": PASSWORD}, format="json")
        self.assertEqual(response.status_code, 200)

    def test_an_owner_of_a_closed_account_with_no_school_is_told_too(self):
        empty = Organization.objects.create(name="Empty Group", slug="empty-closure")
        newcomer = User.objects.create_user("new@owner.ng", PASSWORD)
        OrganizationMembership.objects.create(user=newcomer, organization=empty, role=OrganizationRole.OWNER)
        close_organization(empty, actor=self.operator, reason="Fake sign-up")
        response = APIClient().post(TOKEN_URL, {"identifier": "new@owner.ng", "password": PASSWORD}, format="json")
        self.assertEqual(response.status_code, 403)
        self.assertIn("Empty Group's SkulGen account has been closed", response.json()["detail"])

    def test_reopening_gives_access_back(self):
        close_school(self.school, actor=self.operator, reason="Mistake")
        reopen_organization(self.organization, actor=self.operator)
        pull = self.api(self.teacher).get("/api/v1/sync/pull/", {"school": str(self.school.id), "since": 0})
        self.assertEqual(pull.status_code, 200)

    def test_signing_in_records_when(self):
        APIClient().post(TOKEN_URL, {"identifier": "teacher@brightgate.ng", "password": PASSWORD}, format="json")
        self.teacher.refresh_from_db()
        self.assertIsNotNone(self.teacher.last_login)


class LastSeenTests(ClosureTestCase):
    def pull(self):
        client = APIClient()
        client.force_authenticate(self.teacher)
        return client.get("/api/v1/sync/pull/", {"school": str(self.school.id), "since": 0})

    def test_using_the_school_records_when_at_most_hourly(self):
        self.assertEqual(self.pull().status_code, 200)
        self.teacher_membership.refresh_from_db()
        first = self.teacher_membership.last_seen_at
        self.assertIsNotNone(first)

        self.pull()
        self.teacher_membership.refresh_from_db()
        self.assertEqual(self.teacher_membership.last_seen_at, first, "within the hour nothing is rewritten")

        Membership.objects.filter(pk=self.teacher_membership.pk).update(last_seen_at=first - timedelta(hours=2))
        self.pull()
        self.teacher_membership.refresh_from_db()
        self.assertGreater(self.teacher_membership.last_seen_at, first - timedelta(minutes=1))
        self.assertLessEqual(self.teacher_membership.last_seen_at, timezone.now())
