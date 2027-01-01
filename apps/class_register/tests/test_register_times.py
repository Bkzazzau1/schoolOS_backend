"""Registers in the morning, the afternoon and the evening: how many a stage calls and who sets it, what
parents are told, what a pupil's day becomes, the report card's attendance, and what the heads see."""

import datetime
import uuid

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.academics.models import AcademicClass, AcademicTerm
from apps.class_register.models import ClassDayRegister, RegisterTimes, StudentDay, StudentSessionMark
from apps.class_register.services import (
    DAY_ENTITY, REGISTER_ENTITY, TIMES_ENTITY, register_id, term_attendance_percent,
)
from apps.class_teachers.models import ClassTeacherAssignment
from apps.notifications.models import Notification
from apps.schools.models import Role
from apps.sync.models import SyncRecord
from apps.sync.services import ACCEPTED, REJECTED, apply_mutation

from .test_class_register import ClassRegisterTests


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class RegisterTimesTests(TestCase):
    setUp_base = ClassRegisterTests.setUp
    _member = ClassRegisterTests._member
    _pupil = ClassRegisterTests._pupil
    _parent_of = ClassRegisterTests._parent_of
    _seen = ClassRegisterTests._seen
    _inbox = ClassRegisterTests._inbox

    def setUp(self):
        self.setUp_base()
        self.owner = self._member(Role.PROPRIETOR, "owner@register.test", "Olu", "Owner")
        self.principal = self._member(Role.PRINCIPAL, "principal@register.test", "Pat", "Principal")
        self.head = self._member(Role.TEACHER, "head@register.test", "Halima", "Head")
        self.jss = AcademicClass.objects.create(school=self.school, code="J1", name="JSS 1", section="Secondary",
                                                level_order=7)
        self.dele = self._pupil("STU-9", "Dele", self.jss)
        for section_id, stage in (("sec-primary", "Primary"), ("sec-secondary", "Secondary")):
            SyncRecord.objects.create(school=self.school, entity_type="academic_section", entity_id=section_id,
                                      payload={"id": section_id, "name": f"{stage} School", "stage": stage})
        SyncRecord.objects.create(
            school=self.school, entity_type="owner_job_assignment", entity_id="JOB-1",
            payload={"status": "active", "membershipId": str(self.head.id), "role": "sectionHead",
                     "sectionId": "sec-primary", "title": "Head Teacher", "duties": []},
        )
        self.api = APIClient()

    def _call(self, marks, *, session="morning", day=None, operation="create", base=None):
        entity_id = register_id(self.p1.id, day or self.today, session)
        with self.captureOnCommitCallbacks(execute=True):
            return apply_mutation(self.teacher.user, {
                "id": str(uuid.uuid4()), "tenantId": str(self.school.id), "membershipId": str(self.teacher.id),
                "entityType": REGISTER_ENTITY, "entityId": entity_id, "operation": operation, "baseVersion": base,
                "payload": {"id": entity_id, "entries": [{"studentId": c, "status": s} for c, s in marks.items()]},
            })

    def _set(self, who, stage, times):
        self.api.force_authenticate(who.user)
        return self.api.post(f"/api/v1/schools/{self.school.id}/attendance/times/?membership={who.id}",
                             {"stage": stage, "times": times}, format="json")

    def _get(self, who, path, **params):
        self.api.force_authenticate(who.user)
        return self.api.get(f"/api/v1/schools/{self.school.id}/attendance/{path}/", {"membership": str(who.id), **params})

    # -- how many a day -----------------------------------------------------------------

    def test_two_a_day_unless_the_head_says_otherwise(self):
        self.assertEqual(self._call({"STU-1": "present"}).disposition, ACCEPTED)
        self.assertEqual(self._call({"STU-1": "present"}, session="afternoon").disposition, ACCEPTED)
        refused = self._call({"STU-1": "present"}, session="evening")
        self.assertEqual(refused.disposition, REJECTED)
        self.assertIn("Primary calls 2 registers a day, so there is no evening register", refused.message)

        self.assertEqual(self._set(self.head, "Primary", 3).status_code, 200)
        self.assertEqual(self._call({"STU-1": "present"}, session="evening").disposition, ACCEPTED)
        self.assertEqual(self._set(self.head, "primary", 1).status_code, 200)
        self.assertIn("one register a day", self._call({"STU-1": "absent"}, session="afternoon", operation="update",
                                                       base=1).message)
        self.assertEqual(ClassDayRegister.objects.filter(academic_class=self.p1).count(), 3)

    def test_register_ids_name_the_time_once(self):
        for bad in (f"{self.p1.id}|{self.today}|morning", f"{self.p1.id}|{self.today}|noon", f"{self.p1.id}"):
            outcome = apply_mutation(self.teacher.user, {
                "id": str(uuid.uuid4()), "tenantId": str(self.school.id), "membershipId": str(self.teacher.id),
                "entityType": REGISTER_ENTITY, "entityId": bad, "operation": "create",
                "payload": {"id": bad, "entries": [{"studentId": "STU-1", "status": "present"}]},
            })
            self.assertEqual(outcome.disposition, REJECTED, bad)

    def test_only_the_head_of_a_stage_sets_it(self):
        self.assertEqual(self._set(self.head, "Secondary", 3).status_code, 403)
        self.assertEqual(self._set(self.principal, "Primary", 3).status_code, 403)
        self.assertEqual(self._set(self.principal, "Secondary", 3).status_code, 200)
        self.assertEqual(self._set(self.owner, "Primary", 1).status_code, 200)
        self.assertEqual(self._set(self.admin, "Primary", 2).status_code, 403)
        self.assertEqual(self._set(self.teacher, "Primary", 2).status_code, 403)
        self.assertEqual(self._set(self.mum, "Primary", 2).status_code, 403)
        self.assertEqual(self._set(self.owner, "Primary", 4).status_code, 422)
        self.assertEqual(self._set(self.owner, "Sixth Form", 2).status_code, 422)
        self.assertEqual(dict(RegisterTimes.objects.values_list("stage", "times")), {"primary": 1, "secondary": 3})

    def test_every_teachers_phone_learns_the_number_and_parents_do_not(self):
        self._set(self.head, "Primary", 3)
        seen = self._seen(self.teacher, TIMES_ENTITY)
        self.assertEqual(seen, [{"id": "primary", "stage": "primary", "times": 3,
                                 "sessions": ["morning", "afternoon", "evening"], "setBy": "Halima Head",
                                 "setAt": seen[0]["setAt"]}])
        self.assertEqual(self._seen(self.mum, TIMES_ENTITY), [])

    # -- parents and the day ------------------------------------------------------------

    def test_the_afternoon_tells_parents_only_about_an_absence(self):
        self._call({"STU-1": "present", "STU-2": "present"})
        mail.outbox.clear()
        self._call({"STU-1": "absent", "STU-2": "present"}, session="afternoon")
        self.assertEqual(self._inbox(self.mum), ["Amina is in school today", "Amina is absent this afternoon"])
        self.assertIn("marked absent in the afternoon register by Hauwa Musa today", Notification.objects.get(
            recipient=self.mum, title__contains="afternoon").message)
        self.assertEqual([m.to for m in mail.outbox], [["mum@family.test"]])

        self._call({"STU-1": "present", "STU-2": "present"}, session="afternoon", operation="update", base=1)
        self.assertEqual(self._inbox(self.mum)[-1], "Correction: Amina is in school this afternoon")

    def test_the_day_is_the_morning_mark_unless_they_came_later(self):
        self._call({"STU-1": "absent", "STU-2": "present"})
        self._call({"STU-1": "present", "STU-2": "absent"}, session="afternoon")
        days = {d.student.student_code: d.status for d in StudentDay.objects.all()}
        self.assertEqual(days, {"STU-1": "late", "STU-2": "present"})
        mine = self._seen(self.mum, DAY_ENTITY)[0]
        self.assertEqual((mine["status"], mine["sessions"]), ("late", {"morning": "absent", "afternoon": "present"}))

    def test_the_evening_marks_only_those_at_extra_lessons(self):
        self._set(self.head, "Primary", 3)
        self._call({"STU-1": "present", "STU-2": "present"})
        self._call({"STU-1": "present"}, session="evening")
        self.assertEqual(set(StudentSessionMark.objects.filter(session="evening").values_list(
            "day__student__student_code", flat=True)), {"STU-1"})
        self._call({"STU-2": "absent"}, session="evening", operation="update", base=1)
        self.assertEqual(set(StudentSessionMark.objects.filter(session="evening").values_list(
            "day__student__student_code", "status")), {("STU-2", "absent")})
        self.assertEqual(StudentDay.objects.get(student=self.amina).status, "present")

    # -- the report card ----------------------------------------------------------------

    def test_the_report_card_counts_mornings_and_afternoons(self):
        self._set(self.head, "Primary", 3)
        term = AcademicTerm.objects.create(session=self.session, code="t1", name="First Term", sequence=1,
                                           starts_on=self.today - datetime.timedelta(days=20),
                                           ends_on=self.today + datetime.timedelta(days=20))
        self.assertIsNone(term_attendance_percent(self.amina, term))
        yesterday = self.today - datetime.timedelta(days=1)
        self._call({"STU-1": "present"}, day=yesterday)
        self._call({"STU-1": "absent"}, day=yesterday, session="afternoon")
        self._call({"STU-1": "present"}, day=yesterday, session="evening")
        self._call({"STU-1": "late"})
        self._call({"STU-1": "excused"}, session="afternoon")
        # Present, absent, late; the evening and the excused afternoon count neither way.
        self.assertEqual(term_attendance_percent(self.amina, term), 67)

    # -- what the heads see -------------------------------------------------------------

    def test_each_head_sees_their_own_stage_today(self):
        ClassTeacherAssignment.objects.create(
            school=self.school, external_id="CT-9", academic_class=self.jss, session=self.session,
            teacher_membership=self.other_teacher, started_at=timezone.now(),
        )
        self._call({"STU-1": "present", "STU-2": "absent"})
        response = self._get(self.head, "summary")
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual([row["name"] for row in body["classes"]], ["Primary 1", "Primary 2"])
        p1 = body["classes"][0]
        self.assertEqual((p1["pupils"], p1["classTeacher"]), (2, "Hauwa Musa"))
        self.assertEqual({k: p1["sessions"]["morning"][k] for k in ("taken", "present", "absent", "by")},
                         {"taken": True, "present": 1, "absent": 1, "by": "Hauwa Musa"})
        self.assertEqual(p1["sessions"]["afternoon"], {"taken": False})
        self.assertEqual(body["totals"]["pupils"], 3)
        self.assertEqual({k: body["totals"]["morning"][k] for k in ("classes", "taken", "present")},
                         {"classes": 2, "taken": 1, "present": 1})
        self.assertEqual(body["stages"], [{"stage": "primary", "name": "Primary", "times": 2,
                                           "sessions": ["morning", "afternoon"], "setBy": "", "setAt": None,
                                           "mayChange": True}])

        secondary = self._get(self.principal, "summary").json()
        self.assertEqual([row["name"] for row in secondary["classes"]], ["JSS 1"])
        self.assertEqual(secondary["classes"][0]["classTeacher"], "Other Teacher")
        self.assertEqual(len(self._get(self.admin, "summary").json()["classes"]), 3)
        self.assertEqual(len(self._get(self.owner, "summary").json()["classes"]), 3)
        for nobody in (self.teacher, self.mum):
            self.assertEqual(self._get(nobody, "summary").status_code, 403)
        self.assertEqual(self._get(self.head, "summary", date="soon").status_code, 422)

    def test_a_register_pupil_by_pupil(self):
        self._call({"STU-1": "late"})
        body = self._get(self.head, "register", classId=str(self.p1.id), date=self.today.isoformat()).json()
        self.assertEqual((body["taken"], body["by"]), (True, "Hauwa Musa"))
        self.assertEqual([(e["studentName"], e["status"]) for e in body["entries"]],
                         [("Amina Pupil", "late"), ("Bala Pupil", "")])
        self.assertEqual(body["counts"]["late"], 1)
        afternoon = self._get(self.head, "register", classId=str(self.p1.id), session="afternoon").json()
        self.assertFalse(afternoon["taken"])
        self.assertEqual(self._get(self.principal, "register", classId=str(self.p1.id)).status_code, 404)
        self.assertEqual(self._get(self.head, "register", classId="nope").status_code, 404)
        self.assertEqual(self._get(self.head, "register", classId=str(self.p1.id), session="night").status_code, 422)
