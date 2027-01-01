"""A school with every role, a Primary class (North campus) and a Secondary class (South campus), Mathematics in both
on the timetable next week, a teacher who teaches both, a second teacher, and media kept in a temporary folder."""

import base64
import io
import itertools
import shutil
import tempfile
import uuid
from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone
from PIL import Image, ImageDraw

from apps.academics.models import (
    AcademicClass, AcademicSession, AcademicTerm, ClassSubject, CurriculumTopic, Subject, TeachingAssignment,
)
from apps.lesson_delivery import services, signatures
from apps.schools.models import Membership, Role
from apps.staff.tests.helpers import PASSWORD, StaffTestCase
from apps.sync.models import SyncRecord
from apps.timetable.models import TimetableEntry

NORTH, SOUTH = "CAMPUS-NORTH", "CAMPUS-SOUTH"
_ids = itertools.count(1)


def drawn_signature(size=(600, 200), see_through=True) -> bytes:
    """A signature as the app draws it (dark strokes on a transparent page), or as a photo of one on paper."""
    page = Image.new("RGBA" if see_through else "RGB", size, (0, 0, 0, 0) if see_through else (236, 233, 228))
    pen = ImageDraw.Draw(page)
    pen.line([(60, 140), (140, 50), (200, 150), (280, 60), (360, 140), (460, 70)], fill=(20, 30, 90, 255) if see_through
             else (30, 35, 60), width=7)
    out = io.BytesIO()
    page.save(out, format="PNG" if see_through else "JPEG")
    return out.getvalue()


def as_base64(data: bytes) -> str:
    return base64.b64encode(data).decode()


@override_settings(MEDIA_STORAGE_BACKEND="local")
class LessonPlansTestCase(StaffTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._root = tempfile.mkdtemp(prefix="skulgen_lesson_plan_test_")
        cls._root_override = override_settings(MEDIA_LOCAL_ROOT=cls._root)
        cls._root_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._root_override.disable()
        shutil.rmtree(cls._root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.teacher = self.members["teacher"]
        self.principal = self.members["principal"]
        self.admin = self.members["administrator"]
        self.other_teacher = self.member(Role.TEACHER, "teacher2@school.ng")
        for campus_id, name in ((NORTH, "North"), (SOUTH, "South")):
            SyncRecord.objects.create(school=self.school, entity_type="campus", entity_id=campus_id,
                                      payload={"id": campus_id, "name": name})
        for section_id, stage, campus_id in (("primary", "Primary", NORTH), ("secondary", "Secondary", SOUTH)):
            SyncRecord.objects.create(
                school=self.school, entity_type="academic_section", entity_id=section_id,
                payload={"id": section_id, "name": f"{stage} School", "stage": stage, "campusId": campus_id},
            )
        today = timezone.localdate()
        self.session = AcademicSession.objects.create(
            school=self.school, code="2026", name="2026/2027", starts_on=today - timedelta(days=30),
            ends_on=today + timedelta(days=300),
        )
        self.term = AcademicTerm.objects.create(
            session=self.session, code="t1", name="First Term", sequence=1, starts_on=today - timedelta(days=10),
            ends_on=today + timedelta(days=50), status="active",
        )
        maths = Subject.objects.create(school=self.school, code="MTH", name="Mathematics")
        self.primary = AcademicClass.objects.create(school=self.school, code="P5A", name="Primary 5A",
                                                    section="Primary", level_order=5, campus_id=NORTH)
        self.jss = AcademicClass.objects.create(school=self.school, code="JSS1A", name="JSS 1A", section="Secondary",
                                                level_order=7, campus_id=SOUTH)
        self.primary_maths = ClassSubject.objects.create(session=self.session, academic_class=self.primary, subject=maths)
        self.jss_maths = ClassSubject.objects.create(session=self.session, academic_class=self.jss, subject=maths)
        self.teach(self.teacher, self.jss_maths)
        self.teach(self.teacher, self.primary_maths)
        # Next Monday and the Monday after: always after the teaching started, always inside the term.
        self.monday = today + timedelta(days=7 - today.weekday())
        self.topics = {}
        self.entries = {}
        for class_subject in (self.primary_maths, self.jss_maths):
            self.topics[class_subject.id] = CurriculumTopic.objects.create(
                class_subject=class_subject, term=self.term, sequence=3, title="Simple equations")
            for day in (1, 3):  # Monday and Wednesday
                self.entries[(class_subject.id, day)] = TimetableEntry.objects.create(
                    school=self.school, external_id=f"TT-{uuid.uuid4().hex[:8]}", term=self.term,
                    class_subject=class_subject, day_of_week=day, period_number=day + 1,
                    starts_at=time(8 + day, 0), ends_at=time(8 + day, 40), room="Room 4",
                )

    # -- people ---------------------------------------------------------------------------------------------------

    def member(self, role, email):
        user = get_user_model().objects.create_user(email, PASSWORD)
        return Membership.objects.create(user=user, school=self.school, role=role)

    def teach(self, membership, class_subject):
        TeachingAssignment.objects.create(
            school=self.school, external_id=f"TA-{uuid.uuid4().hex[:8]}", class_subject=class_subject,
            teacher_membership=membership, started_at=timezone.now() - timedelta(days=5),
        )

    def job(self, membership, *, duties=(), role="custom", section_id=None, campus_id=None, title="Head Teacher",
            name=""):
        payload = {"status": "active", "membershipId": str(membership.id), "duties": list(duties), "role": role,
                   "title": title, "name": name}
        if section_id:
            payload["sectionId"] = section_id
        if campus_id:
            payload["campusId"] = campus_id
        SyncRecord.objects.create(school=self.school, entity_type="owner_job_assignment",
                                  entity_id=f"JOB-{uuid.uuid4().hex[:6]}", payload=payload)

    def head_teacher(self, stage="primary", role=Role.TEACHER, email="head@school.ng"):
        person = self.member(role, email)
        self.job(person, role="sectionHead", section_id=stage, title="Head Teacher")
        return person

    def sign_with(self, membership, data=None):
        return signatures.save(membership, {"picture": as_base64(data or drawn_signature())})

    # -- plans ----------------------------------------------------------------------------------------------------

    def plan(self, class_subject=None, *, day=1, weeks_ahead=0, submit=True, who=None, **over):
        class_subject = class_subject or self.primary_maths
        lesson = self.monday + timedelta(days=day - 1 + 7 * weeks_ahead)
        payload = {
            "id": f"LP-{next(_ids)}",
            "timetableEntryId": self.entries[(class_subject.id, day)].external_id,
            "lessonDate": lesson.isoformat(),
            "topicId": str(self.topics[class_subject.id].id),
            "action": "submit" if submit else "saveDraft",
            "objectives": "Pupils solve one-step equations.",
            "starter": "Mental arithmetic warm-up.",
            "activities": "Worked examples, then pairs practise.\n\nExit ticket.",
            "assessment": "Five questions at the end.",
            "resources": "Textbook page 42.",
            **over,
        }
        with self.captureOnCommitCallbacks(execute=True):
            return services.upsert_plan(membership=who or self.teacher, payload=payload)

    # -- the endpoints --------------------------------------------------------------------------------------------

    def url(self, path, school=None):
        return f"/api/v1/schools/{(school or self.school).id}/lesson-plans/{path}"

    def get(self, path, who, params=None):
        self.client.force_authenticate(who.user)
        return self.client.get(self.url(path), {"membership": str(who.id), **(params or {})})

    def post(self, path, body, who):
        self.client.force_authenticate(who.user)
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(f"{self.url(path)}?membership={who.id}", body, format="json")

    def decide(self, plan, action, who, status=200, **body):
        plan.refresh_from_db()
        body.setdefault("version", plan.version)
        body.setdefault("requestId", f"req-{next(_ids)}")
        response = self.post(f"{plan.id}/{action}/", body, who)
        self.assertEqual(response.status_code, status, response.content)
        return response.json()
