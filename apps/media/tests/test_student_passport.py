"""A student's passport photograph is an ordinary media file attached to the
student's registration (apps/students/passport.py). The office adds it; whoever
may see the registration may see it; nobody else can do either."""

from apps.media.constants import Status
from apps.students import passport
from apps.sync.models import SyncRecord

from .base import MediaTestCase, make_png


class StudentPassportTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.registration_id = "REG-PASSPORT-1"
        SyncRecord.objects.create(
            school=self.school, entity_type="student_registration", entity_id=self.registration_id,
            payload={"registrationId": self.registration_id, "firstName": "Amina", "surname": "Bello", "status": "Active"},
        )

    def upload_passport(self, who, owner_id=None):
        return self.upload_all(
            owner_type="student_registration", owner_id=owner_id or self.registration_id, category="profile_photo",
            data=make_png(30, 40), file_name="passport.jpg", who=who,
        )

    def listed(self, who):
        return self.get(f"assets/?ownerType=student_registration&ownerId={self.registration_id}", who=who)

    def test_the_office_adds_a_passport_and_it_becomes_the_students_photo(self):
        asset = self.upload_passport(self.administrator)
        self.assertEqual(asset["status"], Status.AVAILABLE)
        self.assertEqual(str(passport.current(self.school, self.registration_id).id), asset["id"])
        self.assertTrue(self.download_bytes(asset["id"], thumbnail=True, who=self.administrator))

    def test_the_newest_passport_is_the_current_one(self):
        self.upload_passport(self.administrator)
        newer = self.upload_passport(self.administrator)
        self.assertEqual(str(passport.current(self.school, self.registration_id).id), newer["id"])

    def test_the_owner_and_principal_can_see_it_but_not_add_one(self):
        self.upload_passport(self.administrator)
        for who in (self.owner, self.principal):
            seen = self.listed(who)
            self.assertEqual(seen.status_code, 200)
            self.assertEqual(len(seen.json()["assets"]), 1)
            refused = self.initiate(
                owner_type="student_registration", owner_id=self.registration_id, category="profile_photo",
                data=make_png(), who=who,
            )
            self.assertEqual(refused.status_code, 403)

    def test_teachers_parents_and_students_can_neither_see_nor_add_one(self):
        self.upload_passport(self.administrator)
        for who in (self.teacher, self.parent, self.student):
            self.assertEqual(self.listed(who).status_code, 403)
            refused = self.initiate(
                owner_type="student_registration", owner_id=self.registration_id, category="profile_photo",
                data=make_png(), who=who,
            )
            self.assertEqual(refused.status_code, 403)

    def test_a_registration_that_does_not_exist_here_is_not_found(self):
        missing = self.initiate(
            owner_type="student_registration", owner_id="REG-NOT-HERE", category="profile_photo",
            data=make_png(), who=self.administrator,
        )
        self.assertEqual(missing.status_code, 404)
        self.assertIsNone(passport.current(self.school, "REG-NOT-HERE"))


class StudentPassportImageTests(MediaTestCase):
    """The passport itself, by student ID, for a report card or an ID card -
    to the school's leadership, to the student, and to the student's own
    parent; to nobody else."""

    def setUp(self):
        super().setUp()
        from django.contrib.auth import get_user_model

        from apps.schools.models import Membership, Role
        from apps.students.models import GuardianLink, Student, StudentRegistration

        User = get_user_model()
        self.child = Student.objects.create(
            school=self.school, admission_number="BG/001", student_code="STU-PP-1",
            first_name="Amina", surname="Bello", account_user=self.student.user,
        )
        StudentRegistration.objects.create(
            school=self.school, registration_id="REG-PP-1", student=self.child, first_name="Amina", surname="Bello",
            gender="Female", academic_section="Primary", proposed_class="Primary 1", primary_guardian="Sani Bello",
            guardian_phone="08039998877", admission_number="BG/001", student_code="STU-PP-1", status="active",
        )
        SyncRecord.objects.create(
            school=self.school, entity_type="student_registration", entity_id="REG-PP-1",
            payload={"registrationId": "REG-PP-1", "status": "Active"},
        )
        GuardianLink.objects.create(student=self.child, account_user=self.parent.user, name="Sani Bello", phone="08039998877", is_primary=True)
        self.other_parent = Membership.objects.create(
            user=User.objects.create_user("parent2@school.ng", "a-long-test-password-1"), school=self.school, role=Role.PARENT,
        )
        self.other_student = Membership.objects.create(
            user=User.objects.create_user("student2@school.ng", "a-long-test-password-1"), school=self.school, role=Role.STUDENT,
        )

    def passport_of(self, code, who):
        self.client.force_authenticate(who.user)
        return self.client.get(f"/api/v1/schools/{self.school.id}/students/passport/?student={code}&membership={who.id}")

    def test_no_passport_yet_is_said_plainly(self):
        answer = self.passport_of("STU-PP-1", self.administrator)
        self.assertEqual(answer.status_code, 404)
        self.assertEqual(answer.json()["code"], "no_passport")

    def test_the_school_the_student_and_their_own_parent_get_the_image(self):
        image = make_png(30, 40)
        self.upload_all(
            owner_type="student_registration", owner_id="REG-PP-1", category="profile_photo",
            data=image, file_name="passport.png", who=self.administrator,
        )
        for who in (self.owner, self.principal, self.administrator, self.student, self.parent):
            answer = self.passport_of("STU-PP-1", who)
            self.assertEqual(answer.status_code, 200, who.role)
            self.assertEqual(answer["Content-Type"], "image/png")
            self.assertEqual(answer.content, image)
            self.assertIn("private", answer["Cache-Control"])

    def test_nobody_else_learns_anything(self):
        self.upload_all(
            owner_type="student_registration", owner_id="REG-PP-1", category="profile_photo",
            data=make_png(), file_name="passport.png", who=self.administrator,
        )
        for who in (self.teacher, self.other_parent, self.other_student):
            answer = self.passport_of("STU-PP-1", who)
            self.assertEqual(answer.status_code, 404, who.role)
            self.assertEqual(answer.json()["code"], "not_found")
        self.assertEqual(self.passport_of("STU-NOBODY", self.administrator).json()["code"], "not_found")
