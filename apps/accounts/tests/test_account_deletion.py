from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APITestCase

from apps.accounts.models import DeviceToken, LoginIdentity, LoginIdentityKind
from apps.invitations.models import StaffLink
from apps.organizations.models import Organization, OrganizationMembership, OrganizationRole
from apps.schools.models import Membership, Role, School

User = get_user_model()
PASSWORD = "a-long-test-password-1"

TOKEN_URL = "/api/v1/auth/token/"
REFRESH_URL = "/api/v1/auth/token/refresh/"
DELETE_URL = "/api/v1/auth/account/delete/"
ME_URL = "/api/v1/me/"
WEB_URL = "/account/delete/"


class Base:
    def setUp(self):
        cache.clear()
        self.organization = Organization.objects.create(name="BrightGate Group", slug="brightgate-group")
        self.school = School.objects.create(
            name="BrightGate Academy", slug="brightgate", organization=self.organization
        )
        self.owner = User.objects.create_user("owner@school.ng", PASSWORD, first_name="Ibrahim")
        OrganizationMembership.objects.create(
            user=self.owner, organization=self.organization, role=OrganizationRole.OWNER
        )
        Membership.objects.create(user=self.owner, school=self.school, role=Role.PROPRIETOR)
        self.teacher = User.objects.create_user(
            "teacher@school.ng", PASSWORD, first_name="Amina", last_name="Bello"
        )
        self.teacher_membership = Membership.objects.create(
            user=self.teacher, school=self.school, role=Role.TEACHER
        )


class AccountDeletionApiTests(Base, APITestCase):
    def sign_in(self, email):
        return self.client.post(TOKEN_URL, {"email": email, "password": PASSWORD}, format="json").json()

    def delete_as(self, email, password=PASSWORD):
        tokens = self.sign_in(email)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        response = self.client.post(DELETE_URL, {"password": password}, format="json")
        return tokens, response

    def test_deleting_requires_authentication(self):
        response = self.client.post(DELETE_URL, {"password": PASSWORD}, format="json")
        self.assertEqual(response.status_code, 401)

    def test_a_wrong_password_deletes_nothing(self):
        _, response = self.delete_as("teacher@school.ng", password="not-the-password")
        self.assertEqual(response.status_code, 400)
        self.teacher.refresh_from_db()
        self.assertTrue(self.teacher.is_active)
        self.assertEqual(self.teacher.email, "teacher@school.ng")

    def test_a_missing_password_deletes_nothing(self):
        tokens = self.sign_in("teacher@school.ng")
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        response = self.client.post(DELETE_URL, {}, format="json")
        self.assertEqual(response.status_code, 400)
        self.teacher.refresh_from_db()
        self.assertTrue(self.teacher.is_active)

    def test_deleting_removes_the_login_and_every_personal_detail_on_it(self):
        LoginIdentity.objects.create(
            user=self.teacher, kind=LoginIdentityKind.PARENT_PHONE,
            identifier="08031234567", normalized_identifier="+2348031234567",
        )
        DeviceToken.objects.create(user=self.teacher, platform="android", token="push-token-1")
        _, response = self.delete_as("teacher@school.ng")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"deleted": True})

        self.teacher.refresh_from_db()
        self.assertFalse(self.teacher.is_active)
        self.assertFalse(self.teacher.has_usable_password())
        self.assertIsNotNone(self.teacher.deleted_at)
        self.assertNotIn("teacher", self.teacher.email)
        self.assertTrue(self.teacher.email.endswith("@deleted.skulgen.invalid"))
        self.assertEqual((self.teacher.first_name, self.teacher.last_name), ("Deleted", "account"))
        self.assertFalse(LoginIdentity.objects.filter(user=self.teacher).exists())
        self.assertFalse(DeviceToken.objects.filter(user=self.teacher).exists())
        self.teacher_membership.refresh_from_db()
        self.assertFalse(self.teacher_membership.is_active)

    def test_every_session_stops_working_after_deletion(self):
        other_session = self.sign_in("teacher@school.ng")
        tokens, response = self.delete_as("teacher@school.ng")
        self.assertEqual(response.status_code, 200)

        self.assertEqual(self.client.get(ME_URL).status_code, 401)
        self.client.credentials()
        for refresh in (tokens["refresh"], other_session["refresh"]):
            refreshed = self.client.post(REFRESH_URL, {"refresh": refresh}, format="json")
            self.assertEqual(refreshed.status_code, 401)
        again = self.client.post(TOKEN_URL, {"email": "teacher@school.ng", "password": PASSWORD}, format="json")
        self.assertIn(again.status_code, (401, 403))

    def test_the_email_address_can_register_again_afterwards(self):
        self.delete_as("teacher@school.ng")
        fresh = User.objects.create_user("teacher@school.ng", PASSWORD)
        self.assertNotEqual(fresh.id, self.teacher.id)

    def test_a_staff_login_is_unlinked_from_its_staff_record(self):
        StaffLink.objects.create(school=self.school, staff_id="STF-1", membership=self.teacher_membership)
        _, response = self.delete_as("teacher@school.ng")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(StaffLink.objects.filter(school=self.school, staff_id="STF-1").exists())

    def test_the_only_owner_of_an_organization_with_a_school_is_refused(self):
        _, response = self.delete_as("owner@school.ng")
        self.assertEqual(response.status_code, 409)
        self.assertIn("BrightGate Group", response.json()["detail"])
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.is_active)
        self.assertEqual(self.owner.email, "owner@school.ng")
        self.assertTrue(Membership.objects.get(user=self.owner).is_active)

    def test_an_owner_can_delete_once_someone_else_also_owns_the_organization(self):
        OrganizationMembership.objects.create(
            user=self.teacher, organization=self.organization, role=OrganizationRole.OWNER
        )
        _, response = self.delete_as("owner@school.ng")
        self.assertEqual(response.status_code, 200)
        self.organization.refresh_from_db()
        self.assertTrue(self.organization.is_active)
        self.assertFalse(OrganizationMembership.objects.get(user=self.owner).is_active)

    def test_an_organization_with_no_school_closes_with_its_only_owner(self):
        self.school.is_active = False
        self.school.save(update_fields=["is_active"])
        _, response = self.delete_as("owner@school.ng")
        self.assertEqual(response.status_code, 200)
        self.organization.refresh_from_db()
        self.assertFalse(self.organization.is_active)

    def test_an_operator_account_is_refused(self):
        self.teacher.is_staff = True
        self.teacher.save(update_fields=["is_staff"])
        _, response = self.delete_as("teacher@school.ng")
        self.assertEqual(response.status_code, 409)
        self.teacher.refresh_from_db()
        self.assertTrue(self.teacher.is_active)


class AccountDeletionWebPageTests(Base, TestCase):
    def post(self, **over):
        data = {"identifier": "teacher@school.ng", "password": PASSWORD, "confirm": "yes", **over}
        return self.client.post(WEB_URL, data)

    def test_the_page_explains_what_is_deleted_and_needs_no_sign_in(self):
        response = self.client.get(WEB_URL)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Delete your SkulGen account")
        self.assertContains(response, "What a school keeps")

    def test_the_right_login_and_password_delete_the_account(self):
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your account has been deleted")
        self.teacher.refresh_from_db()
        self.assertFalse(self.teacher.is_active)

    def test_a_wrong_password_deletes_nothing_and_says_no_more_than_sign_in_does(self):
        wrong = self.post(password="nope")
        unknown = self.post(identifier="nobody@school.ng")
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(unknown.status_code, 400)
        self.assertContains(wrong, "The login ID or password is not correct.", status_code=400)
        self.assertContains(unknown, "The login ID or password is not correct.", status_code=400)
        self.teacher.refresh_from_db()
        self.assertTrue(self.teacher.is_active)

    def test_the_confirmation_box_must_be_ticked(self):
        response = self.post(confirm="")
        self.assertEqual(response.status_code, 400)
        self.teacher.refresh_from_db()
        self.assertTrue(self.teacher.is_active)

    def test_a_sole_owner_is_told_why_and_keeps_the_account(self):
        response = self.post(identifier="owner@school.ng")
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "BrightGate Group", status_code=409)
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.is_active)

    def test_repeated_attempts_are_cut_off(self):
        for _ in range(10):
            self.post(password="nope")
        response = self.post()
        self.assertEqual(response.status_code, 429)
        self.teacher.refresh_from_db()
        self.assertTrue(self.teacher.is_active)
