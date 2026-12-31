"""A school with every role, a Primary class on one campus and a Secondary class on another, pupils with real
compiled and released report cards, and SkulGen Print turned on.

WeasyPrint does not run everywhere, so these tests stand in for it: each card "drawn" is a one-page PDF (made with
pypdf) whose page width says which pupil it is, so a test can read the order of the cards in a file. test_real_pdf.py
draws real ones where WeasyPrint is installed.
"""

import io
import shutil
import tempfile
import uuid
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from apps.academics.models import (
    AcademicClass, AcademicSession, AcademicTerm, ClassSubject, EnrollmentAcademicContext, Subject,
)
from apps.assessments.models import (
    AssessmentDefinition, AssessmentRecipient, AssessmentScore, AssessmentState, AssessmentType,
)
from apps.printing import jobs
from apps.printing.models import PrintSchoolSetting
from apps.report_cards.models import ReportCard
from apps.report_cards.services import (
    generate_report_card, principal_review_report_card, release_report_card, submit_report_card,
)
from apps.staff.tests.helpers import StaffTestCase
from apps.students.models import EnrollmentStatus, Student, StudentEnrollment
from apps.sync.models import SyncRecord

NORTH, SOUTH = "CAMPUS-NORTH", "CAMPUS-SOUTH"


def one_page_pdf(width: int) -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=width, height=842)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def page_widths(data: bytes) -> list[int]:
    from pypdf import PdfReader

    return [round(float(page.mediabox.width)) for page in PdfReader(io.BytesIO(data)).pages]


@override_settings(MEDIA_STORAGE_BACKEND="local")
class PrintTestCase(StaffTestCase):
    #: Stand in for WeasyPrint (False: draw real PDFs, where it runs).
    fake_pdfs = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._root = tempfile.mkdtemp(prefix="skulgen_print_test_")
        cls._root_override = override_settings(MEDIA_LOCAL_ROOT=cls._root)
        cls._root_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._root_override.disable()
        shutil.rmtree(cls._root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.admin = self.members["administrator"]
        self.principal = self.members["principal"]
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
            ends_on=today + timedelta(days=50),
        )
        self.subjects = {}
        self.primary = self.make_class("P5A", "Primary 5A", "Primary")
        self.jss = self.make_class("JSS1A", "JSS 1A", "Secondary")
        PrintSchoolSetting.objects.create(school=self.school, enabled=True)
        self.widths: dict[str, int] = {}
        self.no_photo: set = set()
        self._requests = 0
        stand_ins = [mock.patch("apps.students.passport.of_student", side_effect=self.photo)]
        if self.fake_pdfs:
            stand_ins += [mock.patch("apps.designs.pdf.available", return_value=True),
                          mock.patch("apps.designs.pdf.html_to_pdf", side_effect=self.draw)]
        for patch in stand_ins:
            patch.start()
            self.addCleanup(patch.stop)

    # -- the school's records -----------------------------------------------------------------------------------

    def make_class(self, code, name, section):
        academic_class = AcademicClass.objects.create(school=self.school, code=code, name=name, section=section,
                                                      level_order=len(self.subjects) + 1)
        self.subjects[academic_class.id] = []
        self.add_subject(academic_class, "Mathematics")
        return academic_class

    def add_subject(self, academic_class, name="English"):
        subject, _ = Subject.objects.get_or_create(school=self.school, name=name, defaults={"code": name[:3].upper()})
        self.subjects[academic_class.id].append(
            ClassSubject.objects.create(session=self.session, academic_class=academic_class, subject=subject)
        )

    def pupil(self, academic_class, first, surname, *, score=70, comments=True, release=True, card=True):
        number = Student.objects.filter(school=self.school).count() + 1
        student = Student.objects.create(
            school=self.school, student_code=f"STU-{number:04d}", admission_number=f"ADM-{number:04d}",
            first_name=first, surname=surname,
        )
        enrollment = StudentEnrollment.objects.create(
            school=self.school, student=student, academic_section=academic_class.section, class_name=academic_class.name,
            status=EnrollmentStatus.ACTIVE, is_billable=True, started_at=timezone.now() - timedelta(days=10),
        )
        EnrollmentAcademicContext.objects.create(
            enrollment=enrollment, session=self.session, academic_class=academic_class, entry_term=self.term, source="test",
        )
        self.widths[student.full_name] = 300 + number
        if not card:
            return student
        if score is not None:
            self.score(student, self.subjects[academic_class.id][0], score)
        item = generate_report_card(school=self.school, student=student, term=self.term, actor=self.admin)
        if comments:
            ReportCard.objects.filter(id=item.id).update(
                class_teacher_comment="A careful worker.", principal_comment="Keep it up.",
            )
        if release:
            submit_report_card(actor=self.admin, external_id=item.external_id)
            if academic_class.section == "Secondary":
                principal_review_report_card(actor=self.principal, external_id=item.external_id, action="approve",
                                             comment="Keep it up." if comments else "")
            release_report_card(actor=self.admin, external_id=item.external_id)
        return student

    def score(self, student, class_subject, value):
        assessment = AssessmentDefinition.objects.create(
            school=self.school, external_id=f"a-{uuid.uuid4().hex}", class_subject=class_subject, term=self.term,
            author_membership=self.admin, assessment_type=AssessmentType.EXAM, state=AssessmentState.RELEASED,
            maximum_score=100, weight=Decimal("100"),
        )
        recipient = AssessmentRecipient.objects.create(
            assessment=assessment, student=student, student_code=student.student_code, student_name=student.full_name,
        )
        AssessmentScore.objects.create(assessment=assessment, recipient=recipient, student=student,
                                       score=Decimal(str(value)))

    def card_of(self, student) -> ReportCard:
        return ReportCard.objects.get(student=student, term=self.term)

    def draw(self, html_text):
        """Stands in for WeasyPrint: a one-page PDF as wide as the number of the pupil on the card."""
        for name, width in self.widths.items():
            if name in html_text:
                return one_page_pdf(width)
        return one_page_pdf(200)

    def photo(self, student):
        return None if student.id in self.no_photo else SimpleNamespace(storage_key="test/no-such-photo.jpg")

    def give_duty(self, membership, *duties, entity_id=None):
        SyncRecord.objects.create(
            school=self.school, entity_type="owner_job_assignment", entity_id=entity_id or f"JOB-{uuid.uuid4().hex[:6]}",
            payload={"status": "active", "membershipId": str(membership.id), "duties": list(duties)},
        )

    def limit(self, membership, campus_id):
        SyncRecord.objects.create(
            school=self.school, entity_type="owner_job_assignment", entity_id=f"JOB-{uuid.uuid4().hex[:6]}",
            payload={"status": "active", "membershipId": str(membership.id), "duties": [], "campusId": campus_id,
                     "scope": "campus"},
        )

    # -- the endpoints ------------------------------------------------------------------------------------------

    def url(self, path, school=None):
        return f"/api/v1/schools/{(school or self.school).id}/printing/{path}"

    def get(self, path, who=None, school=None):
        who = who or self.owner
        self.client.force_authenticate(who.user)
        return self.client.get(self.url(path, school), {"membership": str(who.id)})

    def post(self, path, body=None, who=None, school=None):
        who = who or self.owner
        self.client.force_authenticate(who.user)
        return self.client.post(f"{self.url(path, school)}?membership={who.id}", body or {}, format="json")

    def order(self, classes=None, who=None, **over):
        self._requests += 1
        body = {"requestId": f"req-{self._requests}", "product": "report_card", "termId": str(self.term.id),
                "classIds": [str(c.id) for c in (classes or [self.primary])], **over}
        response = self.post("orders/", body, who=who)
        self.assertIn(response.status_code, (200, 201), response.content)
        return response.json()

    def act(self, order, action, body=None, who=None, status=200):
        response = self.post(f"orders/{order['id']}/{action}/", body, who=who)
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def detail(self, order, who=None):
        response = self.get(f"orders/{order['id']}/", who=who)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def made(self, order, who=None):
        """Send the order for approval and make its files."""
        self.act(order, "submit", who=who)
        jobs.drain()
        return self.detail(order)

    def approved(self, order):
        ready = self.made(order)
        return self.act(order, "approve", {"expectedTotalMinor": ready["price"]["totalMinor"]})

    def file_bytes(self, order, file_json, who=None):
        who = who or self.owner
        self.client.force_authenticate(who.user)
        response = self.client.get(self.url(f"orders/{order['id']}/files/{file_json['id']}/"), {"membership": str(who.id)})
        self.assertEqual(response.status_code, 200, response.content)
        return b"".join(response.streaming_content) if response.streaming else response.content
