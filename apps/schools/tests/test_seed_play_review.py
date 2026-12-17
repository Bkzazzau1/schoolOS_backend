import re
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from rest_framework.test import APITestCase

from apps.academics.models import AcademicClass
from apps.organizations.models import OrganizationMembership, OrganizationRole
from apps.schools.models import Membership, School
from apps.students.models import Student

User = get_user_model()
TOKEN_URL = "/api/v1/auth/token/"
ME_URL = "/api/v1/me/"
DELETE_URL = "/api/v1/auth/account/delete/"


def seed(*args):
    out = StringIO()
    call_command("seed_play_review", *args, stdout=out)
    text = out.getvalue()
    return dict(re.findall(r"login:\s+(\S+)\n\s+password:\s+(\S+)", text)), text


class SeedPlayReviewTests(APITestCase):
    def setUp(self):
        cache.clear()

    def sign_in(self, login, password):
        return self.client.post(TOKEN_URL, {"identifier": login, "password": password}, format="json")

    def test_every_printed_login_signs_in_and_lands_in_the_review_school_without_a_first_login_step(self):
        logins, _ = seed()
        self.assertEqual(len(logins), 4)
        for login, password in logins.items():
            response = self.sign_in(login, password)
            self.assertEqual(response.status_code, 200, login)
            self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['access']}")
            me = self.client.get(ME_URL)
            self.assertEqual(me.status_code, 200, login)
            body = me.json()
            self.assertFalse(body.get("mustChangePassword"), login)
            self.assertEqual({m["schoolName"] for m in body["memberships"]}, {"Play Review Academy"}, login)
            self.client.credentials()

    def test_the_school_has_classes_and_students_and_the_parent_has_two_children(self):
        seed()
        school = School.objects.get(name="Play Review Academy")
        self.assertEqual(Student.objects.filter(school=school).count(), 6)
        self.assertEqual(AcademicClass.objects.filter(school=school, is_active=True).count(), 3)
        self.assertEqual(
            Student.objects.filter(school=school, guardians__phone="08000000101").distinct().count(), 2
        )

    def test_running_it_again_duplicates_nothing(self):
        seed()
        counts = (User.objects.count(), School.objects.count(), Student.objects.count(), Membership.objects.count())
        seed()
        self.assertEqual(
            counts,
            (User.objects.count(), School.objects.count(), Student.objects.count(), Membership.objects.count()),
        )

    def test_keep_passwords_leaves_existing_passwords_working(self):
        logins, _ = seed()
        seed("--keep-passwords")
        login, password = next(iter(logins.items()))
        self.assertEqual(self.sign_in(login, password).status_code, 200)

    def test_a_reviewer_can_delete_the_owner_account_and_a_rerun_puts_it_back(self):
        logins, _ = seed()
        owner_login = "playreview@skulgen.com"
        tokens = self.sign_in(owner_login, logins[owner_login]).json()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        deleted = self.client.post(DELETE_URL, {"password": logins[owner_login]}, format="json")
        self.assertEqual(deleted.status_code, 200)
        self.client.credentials()
        self.assertTrue(School.objects.get(name="Play Review Academy").is_active)

        again, _ = seed()
        self.assertEqual(self.sign_in(owner_login, again[owner_login]).status_code, 200)
        owner = User.objects.get(email=owner_login)
        self.assertTrue(
            OrganizationMembership.objects.filter(user=owner, role=OrganizationRole.OWNER, is_active=True).exists()
        )
