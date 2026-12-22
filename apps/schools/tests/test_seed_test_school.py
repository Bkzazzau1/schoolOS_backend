"""The test school is a second, separate seeded school with a login for every role."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.identity import normalize_parent_phone, normalize_student_admission
from apps.accounts.models import LoginIdentity, LoginIdentityKind
from apps.alumni.models import AlumniProfile, AlumniVerificationStatus
from apps.schools.models import Membership, Role, School


def _logins(output: str) -> dict[str, tuple[str, str]]:
    rows, lines = {}, output.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("  login:"):
            rows[lines[index - 1]] = (line.split(":", 1)[1].strip(), lines[index + 1].split(":", 1)[1].strip())
    return rows


def _user_for(login: str):
    if "@" in login:
        return get_user_model().objects.filter(email__iexact=login).first()
    if login.isdigit():
        kind, normalized = LoginIdentityKind.PARENT_PHONE, normalize_parent_phone(login)
    else:
        kind, normalized = LoginIdentityKind.STUDENT_ADMISSION, normalize_student_admission(login)
    identity = LoginIdentity.objects.filter(kind=kind, normalized_identifier=normalized).first()
    return identity and identity.user


class SeedTestSchoolTests(TestCase):
    def test_every_role_gets_a_login_beside_the_review_school(self):
        call_command("seed_play_review", stdout=StringIO())
        out = StringIO()
        call_command("seed_test_school", stdout=out)
        logins = _logins(out.getvalue())

        school = School.objects.get(name="SkulGen Test School")
        review = School.objects.get(name="Play Review Academy")
        self.assertNotEqual(school.organization_id, review.organization_id)

        roles = {
            "School owner (full access)": Role.PROPRIETOR,
            "School administrator": Role.ADMINISTRATOR,
            "Principal (leads the Secondary section)": Role.PRINCIPAL,
            "Teacher (class teacher of Primary 1, teaches its subjects)": Role.TEACHER,
            "Teacher 2 (class teacher of JSS 1, teaches its subjects)": Role.TEACHER,
            "Bursar (Finance Office)": Role.ACCOUNTANT,
            "Driver (school bus)": Role.DRIVER,
            "Support staff (front desk)": Role.STAFF,
            "Parent": Role.PARENT,
            "Parent 2 (guardian of the other pupils)": Role.PARENT,
            "Student": Role.STUDENT,
            "Student 2 (JSS 1, secondary)": Role.STUDENT,
            "Alumni (a verified former pupil)": Role.ALUMNI,
        }
        self.assertEqual(set(logins), set(roles))
        for who, role in roles.items():
            login, password = logins[who]
            user = _user_for(login)
            self.assertIsNotNone(user, who)
            self.assertTrue(user.check_password(password), who)
            self.assertTrue(
                Membership.objects.filter(user=user, school=school, role=role, is_active=True).exists(), who
            )

        alumni_user = Membership.objects.get(school=school, role=Role.ALUMNI).user
        self.assertEqual(
            AlumniProfile.objects.get(membership__user=alumni_user).verification_status,
            AlumniVerificationStatus.VERIFIED,
        )
        # A graduate signs in as alumni only.
        self.assertFalse(Membership.objects.filter(user=alumni_user, school=school, role=Role.STUDENT, is_active=True).exists())
        self.assertEqual(LoginIdentity.objects.filter(kind=LoginIdentityKind.PARENT_PHONE).count(), 4)

        # Safe to run again, keeping the passwords.
        again = StringIO()
        call_command("seed_test_school", "--keep-passwords", stdout=again)
        self.assertIn("(unchanged)", again.getvalue())
