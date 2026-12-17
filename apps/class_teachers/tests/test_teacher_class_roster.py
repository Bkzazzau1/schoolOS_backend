"""A Teacher's device receives the pupils of the classes that Teacher answers
for - and only those - through the private ``teacher_class_roster`` record."""

import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.academics.models import (
    AcademicClass,
    AcademicSession,
    ClassSubject,
    EnrollmentAcademicContext,
    Subject,
    TeachingAssignment,
)
from apps.class_teachers.models import ClassTeacherAssignment
from apps.class_teachers.roster import (
    TEACHER_CLASS_ROSTER_ENTITY,
    TeacherClassRosterHandler,
    publish_teacher_class_roster,
)
from apps.core.errors import Rejected
from apps.schools.models import Membership, Role, School
from apps.students.models import (
    EnrollmentStatus,
    GuardianLink,
    Student,
    StudentEnrollment,
)
from apps.sync.models import SyncRecord

User = get_user_model()
PASSWORD = "a-long-test-password-1"


class TeacherClassRosterTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Roster School", slug="roster-school")
        self.session = AcademicSession.objects.create(
            school=self.school,
            code="2026",
            name="2026/2027",
            starts_on=datetime.date(2026, 9, 1),
            ends_on=datetime.date(2027, 7, 31),
        )
        self.primary_1 = self._class("P1", "Primary 1", 1)
        self.primary_2 = self._class("P2", "Primary 2", 2)
        self.maths = Subject.objects.create(
            school=self.school, code="MTH", name="Mathematics", section="Primary"
        )
        self.teacher = self._member(Role.TEACHER, "teacher@roster.test")
        self.other_teacher = self._member(Role.TEACHER, "other@roster.test")

    def _class(self, code, name, order):
        return AcademicClass.objects.create(
            school=self.school, code=code, name=name, section="Primary", level_order=order
        )

    def _member(self, role, email):
        return Membership.objects.create(
            user=User.objects.create_user(email, PASSWORD), school=self.school, role=role
        )

    def _teach(self, teacher, academic_class):
        requirement, _ = ClassSubject.objects.get_or_create(
            session=self.session, academic_class=academic_class, subject=self.maths
        )
        return TeachingAssignment.objects.create(
            school=self.school,
            external_id=f"TA-{teacher.id}-{academic_class.code}",
            class_subject=requirement,
            teacher_membership=teacher,
            started_at=timezone.now(),
        )

    def _pupil(self, code, first_name, academic_class, *, with_context=True):
        student = Student.objects.create(
            school=self.school,
            admission_number=f"ADM-{code}",
            student_code=code,
            first_name=first_name,
            surname="Pupil",
        )
        enrollment = StudentEnrollment.objects.create(
            school=self.school,
            student=student,
            academic_section="Primary",
            class_name=academic_class.name,
            started_at=timezone.now(),
        )
        if with_context:
            EnrollmentAcademicContext.objects.update_or_create(
                enrollment=enrollment,
                defaults={"session": self.session, "academic_class": academic_class},
            )
        return student, enrollment

    def _roster(self, teacher):
        record = SyncRecord.objects.filter(
            school=self.school,
            entity_type=TEACHER_CLASS_ROSTER_ENTITY,
            entity_id=str(teacher.id),
        ).first()
        return record

    def _names(self, teacher):
        record = self._roster(teacher)
        return {
            item["className"]: [pupil["name"] for pupil in item["students"]]
            for item in record.payload["classes"]
        }

    def test_a_subject_teacher_receives_only_their_own_class(self):
        self._pupil("STU-1", "Ada", self.primary_1)
        self._pupil("STU-2", "Bola", self.primary_1)
        self._pupil("STU-3", "Chidi", self.primary_2)
        self._teach(self.teacher, self.primary_1)

        self.assertEqual(self._names(self.teacher), {"Primary 1": ["Ada Pupil", "Bola Pupil"]})
        self.assertIsNone(self._roster(self.other_teacher))

    def test_the_record_carries_only_register_details(self):
        student, _ = self._pupil("STU-1", "Ada", self.primary_1)
        GuardianLink.objects.create(
            student=student, name="Mrs Pupil", phone="08000000001", is_primary=True
        )
        self._teach(self.teacher, self.primary_1)

        pupil = self._roster(self.teacher).payload["classes"][0]["students"][0]
        self.assertEqual(
            pupil,
            {
                "id": "STU-1",
                "name": "Ada Pupil",
                "className": "Primary 1",
                "admissionNumber": "ADM-STU-1",
                "gender": "",
                "primaryGuardian": "Mrs Pupil",
                "status": "Active",
            },
        )
        self.assertNotIn("08000000001", str(self._roster(self.teacher).payload))

    def test_a_class_teacher_receives_the_class(self):
        self._pupil("STU-3", "Chidi", self.primary_2)
        ClassTeacherAssignment.objects.create(
            school=self.school,
            external_id="CT-1",
            academic_class=self.primary_2,
            session=self.session,
            teacher_membership=self.teacher,
            started_at=timezone.now(),
        )
        self.assertEqual(self._names(self.teacher), {"Primary 2": ["Chidi Pupil"]})

    def test_a_new_enrolment_reaches_the_teacher(self):
        self._teach(self.teacher, self.primary_1)
        before = self._roster(self.teacher)
        self.assertEqual(self._names(self.teacher), {"Primary 1": []})

        self._pupil("STU-1", "Ada", self.primary_1)
        after = self._roster(self.teacher)
        self.assertEqual(self._names(self.teacher), {"Primary 1": ["Ada Pupil"]})
        self.assertGreater(after.version, before.version)

    def test_an_enrolment_without_a_class_context_is_matched_by_class_name(self):
        self._teach(self.teacher, self.primary_1)
        self._pupil("STU-1", "Ada", self.primary_1, with_context=False)
        EnrollmentAcademicContext.objects.all().delete()
        publish_teacher_class_roster(self.teacher)
        self.assertEqual(self._names(self.teacher), {"Primary 1": ["Ada Pupil"]})

    def test_a_pupil_who_leaves_drops_off_the_roster(self):
        _, enrollment = self._pupil("STU-1", "Ada", self.primary_1)
        self._teach(self.teacher, self.primary_1)
        self.assertEqual(self._names(self.teacher), {"Primary 1": ["Ada Pupil"]})

        enrollment.status = EnrollmentStatus.WITHDRAWN
        enrollment.save(update_fields=["status"])
        self.assertEqual(self._names(self.teacher), {"Primary 1": []})

    def test_a_corrected_name_reaches_the_teacher(self):
        student, _ = self._pupil("STU-1", "Ada", self.primary_1)
        self._teach(self.teacher, self.primary_1)
        student.first_name = "Adaeze"
        student.save()
        self.assertEqual(self._names(self.teacher), {"Primary 1": ["Adaeze Pupil"]})

    def test_an_ended_assignment_takes_the_class_away(self):
        self._pupil("STU-1", "Ada", self.primary_1)
        assignment = self._teach(self.teacher, self.primary_1)
        assignment.ended_at = timezone.now()
        assignment.save(update_fields=["ended_at"])
        self.assertEqual(self._roster(self.teacher).payload["classes"], [])

    def test_a_deactivated_teacher_keeps_no_pupil_names(self):
        self._pupil("STU-1", "Ada", self.primary_1)
        self._teach(self.teacher, self.primary_1)
        self.teacher.is_active = False
        self.teacher.save(update_fields=["is_active"])
        self.assertEqual(self._roster(self.teacher).payload["classes"], [])

    def test_republishing_unchanged_data_does_not_bump_the_version(self):
        self._pupil("STU-1", "Ada", self.primary_1)
        self._teach(self.teacher, self.primary_1)
        version = self._roster(self.teacher).version
        publish_teacher_class_roster(self.teacher)
        self.assertEqual(self._roster(self.teacher).version, version)

    def test_only_the_owning_teacher_can_see_the_record(self):
        self._pupil("STU-1", "Ada", self.primary_1)
        self._teach(self.teacher, self.primary_1)
        payload = self._roster(self.teacher).payload
        handler = TeacherClassRosterHandler()

        self.assertEqual(handler.visible(self.teacher, payload), payload)
        self.assertIsNone(handler.visible(self.other_teacher, payload))
        for role in (Role.PARENT, Role.STUDENT, Role.ADMINISTRATOR):
            member = self._member(role, f"{role}@roster.test")
            self.assertIsNone(handler.visible(member, payload))

    def test_devices_cannot_write_the_record(self):
        handler = TeacherClassRosterHandler()
        with self.assertRaises(Rejected):
            handler.authorize(None)
        with self.assertRaises(Rejected):
            handler.clean(None)
