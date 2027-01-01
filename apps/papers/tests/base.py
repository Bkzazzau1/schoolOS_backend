"""A school with every role, a Primary class and a Secondary class (each on its own campus), Mathematics in both, a
teacher who teaches Mathematics in both and a second Mathematics teacher, and a working vault."""

import itertools
import uuid
from datetime import timedelta

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from apps.academics.models import (
    AcademicClass, AcademicSession, AcademicTerm, ClassSubject, CurriculumTopic, Subject, TeachingAssignment,
)
from apps.schools.models import Membership, Role
from apps.staff.tests.helpers import PASSWORD, StaffTestCase
from apps.sync.models import SyncRecord

KEY = Fernet.generate_key().decode()
NORTH, SOUTH = "CAMPUS-NORTH", "CAMPUS-SOUTH"
_ids = itertools.count(1)


def choice(text="What is 2 + 2?", options=("3", "4", "5", "6"), answer=1, **over):
    return {"id": f"q{next(_ids)}", "type": "choice", "text": text, "options": list(options), "answer": answer, **over}


def theory(text="Solve the equations.", parts=None, **over):
    parts = parts if parts is not None else [
        {"id": f"p{next(_ids)}", "text": r"\(2x + 3 = 7\)", "marks": 2, "answer": r"\(x = 2\)"},
        {"id": f"p{next(_ids)}", "text": "Show your working.", "parts": [
            {"id": f"p{next(_ids)}", "text": "Part one", "marks": 1.5},
            {"id": f"p{next(_ids)}", "text": "Part two", "marks": 2.5, "space": {"kind": "lines", "lines": 4}},
        ]},
    ]
    return {"id": f"q{next(_ids)}", "type": "theory", "text": text, "parts": parts, **over}


def paper_content(*sections):
    if not sections:
        sections = (
            {"id": "sa", "title": "Section A: Objective", "questions": [choice(), choice("Pick the prime.", ["4", "6", "7", "9"], 2)]},
            {"id": "sb", "title": "Section B: Theory", "answer": {"mode": "any", "count": 1},
             "questions": [theory(), theory("Another.", [{"id": f"p{next(_ids)}", "text": "Only part", "marks": 3}])]},
        )
    return {"sections": list(sections)}


@override_settings(BANKCONNECT_SECRET_KEYS=[KEY], MEDIA_STORAGE_BACKEND="local")
class PapersTestCase(StaffTestCase):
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
        self.maths = Subject.objects.create(school=self.school, code="MTH", name="Mathematics")
        self.english = Subject.objects.create(school=self.school, code="ENG", name="English")
        self.primary = AcademicClass.objects.create(school=self.school, code="P5A", name="Primary 5A", section="Primary",
                                                    level_order=5, campus_id=NORTH)
        self.jss = AcademicClass.objects.create(school=self.school, code="JSS1A", name="JSS 1A", section="Secondary",
                                                level_order=7, campus_id=SOUTH)
        self.primary_maths = ClassSubject.objects.create(session=self.session, academic_class=self.primary, subject=self.maths)
        self.jss_maths = ClassSubject.objects.create(session=self.session, academic_class=self.jss, subject=self.maths)
        self.jss_english = ClassSubject.objects.create(session=self.session, academic_class=self.jss, subject=self.english)
        self.teach(self.teacher, self.jss_maths)
        self.teach(self.teacher, self.primary_maths)
        self.topic = CurriculumTopic.objects.create(class_subject=self.jss_maths, term=self.term, sequence=1,
                                                    title="Simple equations")
        self._requests = 0

    # -- people ---------------------------------------------------------------------------------------------------

    def member(self, role, email):
        user = get_user_model().objects.create_user(email, PASSWORD)
        return Membership.objects.create(user=user, school=self.school, role=role)

    def teach(self, membership, class_subject):
        TeachingAssignment.objects.create(
            school=self.school, external_id=f"TA-{uuid.uuid4().hex[:8]}", class_subject=class_subject,
            teacher_membership=membership, started_at=timezone.now() - timedelta(days=5),
        )

    def job(self, membership, *, duties=(), role="custom", section_id=None, campus_id=None):
        payload = {"status": "active", "membershipId": str(membership.id), "duties": list(duties), "role": role}
        if section_id:
            payload["sectionId"] = section_id
        if campus_id:
            payload["campusId"] = campus_id
        SyncRecord.objects.create(school=self.school, entity_type="owner_job_assignment",
                                  entity_id=f"JOB-{uuid.uuid4().hex[:6]}", payload=payload)

    # -- the endpoints --------------------------------------------------------------------------------------------

    def url(self, path, school=None):
        return f"/api/v1/schools/{(school or self.school).id}/papers/{path}"

    def get(self, path, who=None, params=None, school=None):
        who = who or self.teacher
        self.client.force_authenticate(who.user)
        return self.client.get(self.url(path, school), {"membership": str(who.id), **(params or {})})

    def post(self, path, body=None, who=None, school=None):
        who = who or self.teacher
        self.client.force_authenticate(who.user)
        return self.client.post(f"{self.url(path, school)}?membership={who.id}", body or {}, format="json")

    def new_paper(self, class_subject=None, who=None, content=None, **over):
        self._requests += 1
        body = {"requestId": f"req-{self._requests}", "classSubjectId": str((class_subject or self.jss_maths).id),
                "termId": str(self.term.id), "title": "First Term Examination", "minutes": 90,
                "content": content if content is not None else paper_content(), **over}
        response = self.post("", body, who=who)
        self.assertIn(response.status_code, (200, 201), response.content)
        return response.json()

    def act(self, paper, action, body=None, who=None, status=200):
        body = dict(body or {})
        if action in ("save", "submit", "approve", "return") and "version" not in body:
            body["version"] = self.detail(paper, who=who)["version"]
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post(f"{paper['id']}/{action}/", body, who=who)
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def detail(self, paper, who=None):
        response = self.get(f"{paper['id']}/", who=who)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def approved(self, class_subject=None, **over):
        paper = self.new_paper(class_subject, **over)
        self.act(paper, "submit")
        return self.act(paper, "approve", who=self.owner)
