"""The class teacher's daily register: who may call it, what it records, and that each
child's parents see their own child's day and are told about it."""

import datetime
import uuid

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.academics.models import AcademicClass, AcademicSession, EnrollmentAcademicContext
from apps.class_register.models import ClassDayRegister, StudentDay
from apps.class_register.services import DAY_ENTITY, REGISTER_ENTITY, register_id
from apps.class_teachers.models import ClassTeacherAssignment
from apps.notifications.models import Notification
from apps.schools.models import Membership, Role, School
from apps.students.models import GuardianLink, Student, StudentEnrollment
from apps.sync.access_tiers import bypasses_subscription_gate
from apps.sync.pull import pull
from apps.sync.services import ACCEPTED, REJECTED, apply_mutation

User = get_user_model()
PASSWORD = "a-long-test-password-1"


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ClassRegisterTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Register School", slug="register-school")
        self.session = AcademicSession.objects.create(
            school=self.school, code="2026", name="2026/2027",
            starts_on=datetime.date(2026, 9, 1), ends_on=datetime.date(2027, 7, 31),
        )
        self.p1 = AcademicClass.objects.create(school=self.school, code="P1", name="Primary 1", section="Primary", level_order=1)
        self.p2 = AcademicClass.objects.create(school=self.school, code="P2", name="Primary 2", section="Primary", level_order=2)
        self.teacher = self._member(Role.TEACHER, "class.teacher@register.test", "Hauwa", "Musa")
        self.other_teacher = self._member(Role.TEACHER, "other@register.test", "Other", "Teacher")
        self.admin = self._member(Role.ADMINISTRATOR, "admin@register.test", "Ada", "Admin")
        ClassTeacherAssignment.objects.create(
            school=self.school, external_id="CT-1", academic_class=self.p1, session=self.session,
            teacher_membership=self.teacher, started_at=timezone.now(),
        )
        self.amina = self._pupil("STU-1", "Amina", self.p1)
        self.bala = self._pupil("STU-2", "Bala", self.p1)
        self.chidi = self._pupil("STU-3", "Chidi", self.p2)
        self.mum = self._parent_of(self.amina, "mum@register.test", "08000000001", email="mum@family.test")
        self.other_parent = self._parent_of(self.chidi, "chidi.dad@register.test", "08000000003")
        self.today = timezone.localdate()

    # -- helpers -------------------------------------------------------------------------

    def _member(self, role, email, first="", last=""):
        user = User.objects.create_user(email, PASSWORD, first_name=first, last_name=last)
        return Membership.objects.create(user=user, school=self.school, role=role)

    def _pupil(self, code, first_name, academic_class):
        student = Student.objects.create(
            school=self.school, admission_number=f"ADM-{code}", student_code=code, first_name=first_name, surname="Pupil",
        )
        enrollment = StudentEnrollment.objects.create(
            school=self.school, student=student, academic_section="Primary",
            class_name=academic_class.name, started_at=timezone.now(),
        )
        EnrollmentAcademicContext.objects.update_or_create(
            enrollment=enrollment, defaults={"session": self.session, "academic_class": academic_class},
        )
        return student

    def _parent_of(self, student, login_email, phone, email=""):
        parent = self._member(Role.PARENT, login_email)
        GuardianLink.objects.create(student=student, account_user=parent.user, name="Parent", phone=phone, email=email, is_primary=True)
        return parent

    def _call(self, marks, *, who=None, day=None, academic_class=None, operation="create", base=None):
        who = who or self.teacher
        day = day or self.today
        entity_id = register_id((academic_class or self.p1).id, day)
        return apply_mutation(
            who.user,
            {
                "id": str(uuid.uuid4()),
                "tenantId": str(self.school.id),
                "membershipId": str(who.id),
                "entityType": REGISTER_ENTITY,
                "entityId": entity_id,
                "operation": operation,
                "baseVersion": base,
                "payload": {
                    "id": entity_id,
                    "entries": [{"studentId": code, "status": status} for code, status in marks.items()],
                },
            },
        )

    def _seen(self, membership, entity_type):
        return [r["payload"] for r in pull(membership, 0, 500).records if r["entityType"] == entity_type]

    def _inbox(self, parent):
        return list(Notification.objects.filter(recipient=parent).order_by("created_at").values_list("title", flat=True))

    # -- who may call it -----------------------------------------------------------------

    def test_the_class_teacher_calls_the_register_and_every_pupil_gets_their_day(self):
        outcome = self._call({"STU-1": "absent", "STU-2": "present"})

        self.assertEqual(outcome.disposition, ACCEPTED, outcome.message)
        register = ClassDayRegister.objects.get()
        self.assertEqual((register.academic_class, register.date, register.teacher_membership), (self.p1, self.today, self.teacher))
        days = {d.student.student_code: d.status for d in StudentDay.objects.all()}
        self.assertEqual(days, {"STU-1": "absent", "STU-2": "present"})
        stored = self._seen(self.teacher, REGISTER_ENTITY)[0]
        self.assertEqual(stored["className"], "Primary 1")
        self.assertEqual(stored["teacherName"], "Hauwa Musa")
        self.assertEqual(stored["counts"], {"present": 1, "late": 0, "absent": 1, "excused": 0})

    def test_another_teacher_cannot_call_a_class_they_are_not_class_teacher_of(self):
        outcome = self._call({"STU-1": "present"}, who=self.other_teacher)
        self.assertEqual(outcome.disposition, REJECTED)
        self.assertIn("class teacher", outcome.message)
        self.assertFalse(StudentDay.objects.exists())

    def test_the_office_cannot_call_it_either(self):
        self.assertEqual(self._call({"STU-1": "present"}, who=self.admin).disposition, REJECTED)

    def test_a_pupil_from_another_class_is_not_recorded(self):
        outcome = self._call({"STU-1": "present", "STU-3": "absent"})
        self.assertEqual(outcome.disposition, ACCEPTED)
        self.assertEqual(list(StudentDay.objects.values_list("student__student_code", flat=True)), ["STU-1"])

    def test_a_future_day_or_one_too_long_ago_is_refused(self):
        tomorrow = self.today + datetime.timedelta(days=1)
        self.assertIn("not come yet", self._call({"STU-1": "present"}, day=tomorrow).message)
        long_ago = self.today - datetime.timedelta(days=15)
        self.assertIn("14 days", self._call({"STU-1": "present"}, day=long_ago).message)
        last_week = self.today - datetime.timedelta(days=7)
        self.assertEqual(self._call({"STU-1": "present"}, day=last_week).disposition, ACCEPTED)

    def test_a_bad_mark_or_an_empty_register_is_refused(self):
        self.assertEqual(self._call({"STU-1": "sleeping"}).disposition, REJECTED)
        self.assertEqual(self._call({}).disposition, REJECTED)

    def test_the_register_is_never_locked_by_the_plan(self):
        self.assertTrue(bypasses_subscription_gate(REGISTER_ENTITY))

    # -- parents -------------------------------------------------------------------------

    def test_each_parent_sees_only_their_own_childs_day(self):
        self._call({"STU-1": "absent", "STU-2": "present"})
        mine = self._seen(self.mum, DAY_ENTITY)
        self.assertEqual(len(mine), 1)
        self.assertEqual(
            {k: mine[0][k] for k in ("studentId", "studentName", "className", "date", "status", "markedBy")},
            {
                "studentId": "STU-1", "studentName": "Amina Pupil", "className": "Primary 1",
                "date": self.today.isoformat(), "status": "absent", "markedBy": "Hauwa Musa",
            },
        )
        self.assertEqual(self._seen(self.other_parent, DAY_ENTITY), [])
        self.assertEqual(self._seen(self.mum, REGISTER_ENTITY), [], "parents never get the whole class's register")
        self.assertEqual(len(self._seen(self.admin, DAY_ENTITY)), 2)

    def test_parents_are_told_every_mark_and_absences_are_emailed(self):
        with self.captureOnCommitCallbacks(execute=True):
            self._call({"STU-1": "absent", "STU-2": "present"})

        self.assertEqual(self._inbox(self.mum), ["Amina is absent today"])
        note = Notification.objects.get(recipient=self.mum)
        self.assertEqual(note.kind, "attendance")
        self.assertIn("marked absent in the class register by Hauwa Musa today", note.message)
        self.assertEqual(note.data, {"studentId": "STU-1", "date": self.today.isoformat(), "status": "absent",
                                     "session": "morning"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["mum@family.test"])
        self.assertIn("Amina is absent today", mail.outbox[0].subject)
        self.assertIn("Register School via SkulGen", mail.outbox[0].from_email)

    def test_present_late_and_excused_are_told_in_the_app_but_not_emailed(self):
        for status, title in (("present", "Amina is in school today"), ("late", "Amina came late today"), ("excused", "Amina is excused today")):
            with self.subTest(status=status):
                Notification.objects.all().delete()
                StudentDay.objects.all().delete()
                ClassDayRegister.objects.all().delete()
                from apps.sync.models import SyncRecord

                SyncRecord.objects.all().delete()
                mail.outbox.clear()
                with self.captureOnCommitCallbacks(execute=True):
                    self._call({"STU-1": status})
                self.assertEqual(self._inbox(self.mum), [title])
                self.assertEqual(mail.outbox, [])

    def test_saving_again_tells_parents_only_what_changed_and_says_it_was_corrected(self):
        self._call({"STU-1": "absent", "STU-2": "present"})
        self._call({"STU-1": "absent", "STU-2": "present"}, operation="update")
        self.assertEqual(self._inbox(self.mum), ["Amina is absent today"], "nothing new to tell")

        self._call({"STU-1": "late", "STU-2": "present"}, operation="update")
        self.assertEqual(self._inbox(self.mum), ["Amina is absent today", "Correction: Amina came late today"])
        self.assertEqual(StudentDay.objects.get(student=self.amina).status, "late")
        self.assertEqual(self._seen(self.mum, DAY_ENTITY)[-1]["status"], "late")

    def test_a_day_called_late_names_the_day(self):
        yesterday = self.today - datetime.timedelta(days=1)
        self._call({"STU-1": "absent"}, day=yesterday)
        self.assertEqual(self._inbox(self.mum), ["Amina was absent yesterday"])

    def test_a_parent_without_an_app_login_is_still_emailed(self):
        GuardianLink.objects.create(student=self.bala, name="Bala's mum", phone="08000000002", email="bala.mum@family.test")
        with self.captureOnCommitCallbacks(execute=True):
            self._call({"STU-2": "absent"})
        self.assertEqual([m.to for m in mail.outbox], [["bala.mum@family.test"]])
