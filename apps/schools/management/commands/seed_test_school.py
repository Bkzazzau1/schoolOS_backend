"""Create (or repair) the SkulGen Test School, with a login for every kind of user.

    python manage.py seed_test_school

For SkulGen's own testing and for testers the owner brings in. It is built exactly
like the Google Play review school (seed_play_review) - the same invented pupils,
classes, subjects and work, through the app's own sync path - but as a separate
organization with its own logins, phone numbers and record ids, so testers never
touch what Google's reviewers see. On top of the review school's logins it adds a
second teacher, a second parent and a secondary pupil, the Finance Office (bursar),
a driver, a support-staff member and a verified alumnus.

Safe to run again; each run sets fresh passwords unless --keep-passwords is given.
"""

import secrets

from django.core.management.base import CommandError

from apps.accounts.identity import normalize_parent_phone, normalize_student_admission
from apps.accounts.models import LoginIdentity, LoginIdentityKind
from apps.alumni.models import AlumniProfile, AlumniVerificationStatus
from apps.alumni.services import transition_student, verify_profile
from apps.schools.models import Membership, Role
from apps.sync.models import SyncRecord

from .seed_play_review import STUDENTS, Command as PlayReviewCommand, User

#: (who, system role, job title, work area, name, email, phone, NIN, monthly gross)
EXTRA_STAFF = (
    ("Bursar (Finance Office)", "accountant", "Bursar", "Finance", "Test Bursar",
     "test-bursar@skulgen.com", "08000000207", "00000000207", 140000),
    ("Driver (school bus)", "driver", "School Bus Driver", "Transport", "Test Driver",
     "test-driver@skulgen.com", "08000000208", "00000000208", 60000),
    ("Support staff (front desk)", "staff", "Front Desk Officer", "Operations", "Test Front-Desk",
     "test-staff@skulgen.com", "08000000209", "00000000209", 70000),
)
GRADUATE = ("Sample", "Graduate", "Female", "JSS 1", "2009-05-04")
#: Passwords people type from a printed sheet: no 0/O, 1/I/L look-alikes.
READABLE = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


class Command(PlayReviewCommand):
    help = "Create or repair the SkulGen Test School and a login for every kind of user."

    ORGANIZATION_NAME = "SkulGen Test School (testing only)"
    SCHOOL_NAME = "SkulGen Test School"
    OWNER_EMAIL = "test-owner@skulgen.com"
    BACKUP_OWNER_EMAIL = "test-owner2@skulgen.com"
    ADMIN_EMAIL = "test-admin@skulgen.com"
    PARENT_PHONE = "08000000201"
    PARENT_NAME = "Amina Tester"
    TEACHER_EMAIL = "test-teacher@skulgen.com"
    TEACHER_NAME = "Test Teacher"
    TEACHER_PHONE = "08000000203"
    TEACHER_NIN = "00000000203"
    TEACHER_PROPOSAL = "STS-PROPOSAL-TEACHER-1"
    PRINCIPAL_EMAIL = "test-principal@skulgen.com"
    PRINCIPAL_NAME = "Test Principal"
    PRINCIPAL_PHONE = "08000000206"
    PRINCIPAL_NIN = "00000000206"
    PRINCIPAL_PROPOSAL = "STS-PROPOSAL-PRINCIPAL-1"
    SECONDARY_TEACHER = ("Test Subject-Teacher", "test-teacher2@skulgen.com", "08000000205", "00000000205")
    SECONDARY_TEACHER_PROPOSAL = "STS-PROPOSAL-TEACHER-2"
    OTHER_GUARDIAN = ("Sample Guardian", "08000000202")
    #: The parent's own two children are "Tester"s here; the other pupils are the same invented ones.
    STUDENTS = (("Ada", "Tester", *STUDENTS[0][2:]), ("Tobi", "Tester", *STUDENTS[1][2:]), *STUDENTS[2:])
    PREFIX = "STS"
    ID_NAMESPACE = "https://skulgen.com/test-school/"
    LOCATION = "Nigeria (SkulGen test school, no real students)"
    FREE_START_NOTE = "SkulGen test school: never locked, so every feature can be tested."

    def _new_password(self) -> str:
        groups = ("".join(secrets.choice(READABLE) for _ in range(4)) for _ in range(3))
        return "Test-" + "-".join(groups)

    def _more_logins(self, *, school, owner, owner_membership, admin, admin_membership, start_year,
                     keep_passwords, **_):
        rows = []

        # The JSS 1 subject teacher the review school never signs in as.
        teacher2 = User.objects.get(email__iexact=self.SECONDARY_TEACHER[1])
        rows.append(("Teacher 2 (class teacher of JSS 1, teaches its subjects)", self.SECONDARY_TEACHER[1],
                     self._set_password(teacher2, False, keep_passwords)))

        for who, role, title, area, name, email, phone, nin, gross in EXTRA_STAFF:
            membership, created = self._staff(
                owner, owner_membership, proposal=f"{self.PREFIX}-PROPOSAL-{role.upper()}-1", name=name,
                title=title, role=role, area=area, email=email, phone=phone, nin=nin, gross=gross,
            )
            rows.append((who, email, self._set_password(membership.user, created, keep_passwords)))

        guardian = self._identity(LoginIdentityKind.PARENT_PHONE, normalize_parent_phone(self.OTHER_GUARDIAN[1]))
        rows.append(("Parent 2 (guardian of the other pupils)", self.OTHER_GUARDIAN[1],
                     self._set_password(guardian.user, False, keep_passwords)))

        secondary_login, secondary_user = self._student_login(school, f"{self.PREFIX}-REG-{len(self.STUDENTS) + 1:03d}")
        rows.append(("Student 2 (JSS 1, secondary)", secondary_login,
                     self._set_password(secondary_user, False, keep_passwords)))

        alumni_login, alumni_user = self._graduate(school, admin, admin_membership, start_year)
        rows.append(("Alumni (a verified former pupil)", alumni_login,
                     self._set_password(alumni_user, False, keep_passwords)))
        return rows

    def _identity(self, kind, normalized):
        identity = LoginIdentity.objects.select_related("user").filter(
            kind=kind, normalized_identifier=normalized
        ).first()
        if identity is None:
            raise self._missing(normalized)
        return identity

    def _missing(self, what):
        return CommandError(f"The login {what} was not provisioned; nothing was saved.")

    def _student_login(self, school, registration_id):
        registration = SyncRecord.objects.get(
            school=school, entity_type="student_registration", entity_id=registration_id
        ).payload
        login = registration.get("studentLoginId") or registration["admissionNumber"]
        identity = self._identity(LoginIdentityKind.STUDENT_ADMISSION, normalize_student_admission(login))
        return login, identity.user

    def _graduate(self, school, admin, admin_membership, start_year):
        """A former pupil the way the app makes one: registered, then given an alumni identity
        (which also graduates them out of the class, apps/students/alumni_bridge.py) and verified."""
        first, surname, gender, class_name, born = GRADUATE
        registration_id = f"{self.PREFIX}-REG-901"
        student_code = f"{self.PREFIX}-STU-901"
        self._push(admin, admin_membership, "student_registration", registration_id, {
            "registrationId": registration_id,
            "firstName": first, "surname": surname, "otherName": "",
            "dateOfBirth": born, "gender": gender, "academicSection": self.SECONDARY,
            "proposedClass": class_name, "previousSchool": "", "address": "1 Review Close, Lagos",
            "admissionNumber": f"{self.PREFIX}/{start_year - 3}/901", "studentId": student_code,
            "status": "Active",
            "primaryGuardian": self.OTHER_GUARDIAN[0], "relationship": "Guardian",
            "guardianPhone": self.OTHER_GUARDIAN[1], "guardianEmail": "",
            "familyAccount": "", "siblingLink": "",
            "birthCertificateStatus": "", "previousSchoolRecordStatus": "",
            "guardianIdentificationStatus": "", "financeSetupStatus": "", "transportMealStatus": "",
            "sourceApplicantReference": "",
        })
        login, user = self._student_login(school, registration_id)
        registration = SyncRecord.objects.get(
            school=school, entity_type="student_registration", entity_id=registration_id
        ).payload

        alumni = Membership.objects.filter(user=user, school=school, role=Role.ALUMNI, is_active=True).first()
        if alumni is None:
            student = Membership.objects.filter(user=user, school=school, role=Role.STUDENT).first()
            if student is None:
                raise self._missing(login)
            if not student.is_active:
                student.is_active = True
                student.save(update_fields=["is_active"])
            transition_student(admin_membership, {
                "studentMembershipId": student.id,
                "admissionNumber": registration["admissionNumber"],
                "graduationYear": start_year,
                "graduationSet": f"Class of {start_year}",
            })
            alumni = Membership.objects.get(user=user, school=school, role=Role.ALUMNI, is_active=True)
        profile = AlumniProfile.objects.get(membership=alumni)
        if profile.verification_status != AlumniVerificationStatus.VERIFIED:
            verify_profile(admin_membership, alumni.id, "Seeded test graduate.")

        # A graduate signs in as alumni only.
        Membership.objects.filter(user=user, school=school, role=Role.STUDENT).update(is_active=False)
        return login, user
