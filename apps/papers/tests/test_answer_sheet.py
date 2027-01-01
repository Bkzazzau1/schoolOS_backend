"""A question paper's objective answer sheet (answer_sheet.py, GET papers/<id>/answer-sheet/).

WeasyPrint is stood in for: each PDF "drawn" has as many blank pages as the HTML has sheet pages."""

import io
import re
from unittest import mock

from apps.academics.models import EnrollmentAcademicContext
from apps.papers.models import PaperEvent
from apps.students.models import EnrollmentStatus, Student, StudentEnrollment

from .base import PapersTestCase, choice, paper_content, theory


def _pages_pdf(html_text: str) -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(max(len(re.findall(r'<div class="page[ "]', html_text)), 1)):
        writer.add_blank_page(width=595, height=842)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class AnswerSheetTests(PapersTestCase):
    def setUp(self):
        super().setUp()
        self.drawn: list[str] = []

        def draw(html_text):
            self.drawn.append(html_text)
            return _pages_pdf(html_text)

        for patch in (mock.patch("apps.designs.pdf.available", return_value=True),
                      mock.patch("apps.designs.pdf.html_to_pdf", side_effect=draw)):
            patch.start()
            self.addCleanup(patch.stop)

    def sheet(self, paper, who=None, **params):
        return self.get(f"{paper['id']}/answer-sheet/", who=who, params=params)

    def objective(self, count, options=("3", "4", "5", "6")):
        return [choice(f"Question {n}", options) for n in range(count)]

    def test_an_approved_papers_sheet_has_its_objective_sections_questions(self):
        paper = self.approved(content=paper_content(
            {"id": "sa", "title": "Section A: Objective", "questions": self.objective(40, ("a", "b", "c", "d", "e"))},
            {"id": "sb", "title": "Section B: Theory", "questions": [theory()]},
        ))
        response = self.sheet(paper)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Content-Type"], "application/pdf")
        base, answers = self.drawn[-2:]
        self.assertIn('<span class="n">40</span>', answers)
        self.assertNotIn('<span class="n">41</span>', answers)
        self.assertIn('<span class="o">E</span>', answers)
        for text in ("First Term Examination · Section A: Objective", "JSS 1A", "Mathematics", "First Term 2026/2027",
                     "out of 40"):
            self.assertIn(text, base)
        self.assertIn("answer sheet", response["Content-Disposition"])
        event = PaperEvent.objects.filter(paper_id=paper["id"], action="pdf").latest("created_at")
        self.assertEqual(event.detail, {"part": "answer_sheet", "draft": False})

    def test_four_options_give_a_b_c_d_and_a_section_can_be_chosen(self):
        paper = self.approved(content=paper_content(
            {"id": "sa", "questions": self.objective(10, ("a", "b", "c", "d", "e"))},
            {"id": "sb", "questions": [theory()]},
            {"id": "sc", "questions": self.objective(20)},
        ))
        self.assertEqual(self.sheet(paper, section=2).status_code, 200)
        self.assertIn('<span class="n">20</span>', self.drawn[-1])
        self.assertNotIn('<span class="o">E</span>', self.drawn[-1])
        self.assertIn("Section C", self.drawn[-2])
        for section in (1, 3, "x"):
            self.assertEqual(self.sheet(paper, section=section).status_code, 422, section)

    def test_only_an_approved_paper_with_an_objective_section_has_one(self):
        draft = self.new_paper()
        response = self.sheet(draft)
        self.assertEqual(response.status_code, 422)
        self.assertIn("Approve", response.json()["message"])
        mixed = self.approved(content=paper_content({"id": "s", "questions": [choice(), theory()]}))
        response = self.sheet(mixed)
        self.assertEqual(response.status_code, 422)
        self.assertIn("multiple-choice questions only", response.json()["message"])
        self.assertEqual(self.sheet(mixed, kind="all").status_code, 422)

    def test_named_sheets_come_from_the_class_roster_for_those_who_see_it(self):
        paper = self.approved(content=paper_content({"id": "sa", "questions": self.objective(30)}))
        for first, surname, status in (("Zainab", "Umar", EnrollmentStatus.ACTIVE), ("Musa", "Garba", EnrollmentStatus.WITHDRAWN)):
            number = Student.objects.filter(school=self.school).count() + 1
            student = Student.objects.create(school=self.school, student_code=f"STU-{number}",
                                             admission_number=f"ADM-{number}", first_name=first, surname=surname)
            enrollment = StudentEnrollment.objects.create(
                school=self.school, student=student, academic_section="Secondary", class_name="JSS 1A", status=status,
                is_billable=True, started_at=self.term.starts_on,
            )
            EnrollmentAcademicContext.objects.create(enrollment=enrollment, session=self.session,
                                                     academic_class=self.jss, entry_term=self.term, source="test")
        response = self.sheet(paper, who=self.owner, kind="named")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("Zainab", self.drawn[-2])
        self.assertNotIn("Musa", self.drawn[-2])
        # the teacher prints the blank sheet to photocopy; the class list is the school's to print
        self.assertEqual(self.sheet(paper).status_code, 200)
        self.assertEqual(self.sheet(paper, kind="named").status_code, 422)

    def test_nobody_who_may_not_open_the_paper_gets_its_sheet(self):
        paper = self.approved(content=paper_content({"id": "sa", "questions": self.objective(5)}))
        self.assertEqual(self.sheet(paper, who=self.other_teacher).status_code, 404)
        with mock.patch("apps.designs.pdf.available", return_value=False):
            self.assertEqual(self.sheet(paper).status_code, 503)
        with mock.patch("apps.designs.pdf.html_to_pdf", side_effect=__import__("apps.designs.pdf").designs.pdf.RendererUnavailable("no")):
            response = self.sheet(paper)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["code"], "pdf_unavailable")
