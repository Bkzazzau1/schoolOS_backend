"""A lesson plan and its delivery exactly as the app sends them (lib/features/teacher/data/
teacher_lesson_plan_repository.dart), through the real sync push endpoint: ids "plan|<entry>|<date>" and
"delivery|<entry>|<date>", and the same fields. The other tests call the services directly, which is how ids the
push endpoint refused went unnoticed."""

import uuid
from datetime import time

from django.utils import timezone

from apps.lesson_delivery.models import LessonDeliveryRecord, LessonPlan, LessonPlanState
from apps.timetable.models import TimetableEntry

from .base import LessonPlansTestCase


class AsTheAppSendsThemTests(LessonPlansTestCase):
    def plan_body(self, entity_id, entry, lesson, action):
        return {
            "id": entity_id, "timetableEntryId": entry.external_id, "lessonDate": lesson, "topicId":
            str(self.topics[self.primary_maths.id].id), "action": action, "objectives": "Solve equations.",
            "starter": "", "activities": "Worked examples.", "assessment": "Exit ticket.", "resources": "",
        }

    def test_a_plan_is_written_submitted_signed_and_delivered(self):
        today = timezone.localdate()
        entry = TimetableEntry.objects.create(  # a lesson today, so it can be delivered
            school=self.school, external_id=str(uuid.uuid4()), term=self.term, class_subject=self.primary_maths,
            day_of_week=today.isoweekday(), period_number=8, starts_at=time(7, 0), ends_at=time(7, 40),
        )
        lesson = today.isoformat()
        plan_id = f"plan|{entry.external_id}|{lesson}"

        created = self.push("teacher_lesson_plan", plan_id, self.plan_body(plan_id, entry, lesson, "saveDraft"),
                            who=self.teacher)
        self.assertEqual(created.status_code, 200, created.content)
        self.assertEqual(created.json()["disposition"], "accepted")
        submitted = self.push("teacher_lesson_plan", plan_id, self.plan_body(plan_id, entry, lesson, "submit"),
                              operation="update", base_version=created.json()["serverVersion"], who=self.teacher)
        self.assertEqual(submitted.status_code, 200, submitted.content)
        plan = LessonPlan.objects.get(school=self.school, external_id=plan_id)
        self.assertEqual(plan.state, LessonPlanState.SUBMITTED)

        head = self.head_teacher("primary")
        self.sign_with(head)
        self.decide(plan, "sign", head)
        plan.refresh_from_db()
        self.assertEqual(plan.state, LessonPlanState.APPROVED)

        delivery_id = f"delivery|{entry.external_id}|{lesson}"
        body = {"id": delivery_id, "timetableEntryId": entry.external_id, "lessonDate": lesson, "planId": plan_id,
                "action": "deliver", "reflection": "Went well.", "homework": "Page 43.", "topicCompleted": True}
        delivered = self.push("lesson_delivery_record", delivery_id, body, who=self.teacher)
        self.assertEqual(delivered.status_code, 200, delivered.content)
        self.assertEqual(LessonDeliveryRecord.objects.get(external_id=delivery_id).state, "delivered")
