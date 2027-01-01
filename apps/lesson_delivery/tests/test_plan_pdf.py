"""Printing lesson plans: one week or every week of the term, signed ones with the signature, the rest stamped."""

import io
import unittest
import uuid
from datetime import time, timedelta
from unittest import mock

from apps.academics.models import ClassSubject, CurriculumTopic, Subject
from apps.designs import shared
from apps.lesson_delivery import plan_pdf
from apps.lesson_delivery.signing import _rows

from apps.timetable.models import TimetableEntry

from .base import LessonPlansTestCase


def fake_pdf(html):
    return b"%PDF-fake " + html.encode()


class PlanPdfTests(LessonPlansTestCase):
    def setUp(self):
        super().setUp()
        self.head = self.head_teacher("primary")
        self.sign_with(self.head)

    def html_for(self, plans, title="Lesson plans"):
        rows = list(_rows(self.school).filter(id__in=[p.id for p in plans]).order_by("lesson_date"))
        return plan_pdf.build(self.school, rows, title=title)

    def test_a_signed_plan_carries_the_signature_name_title_and_date(self):
        plan = self.plan(self.primary_maths)
        self.decide(plan, "sign", self.head)
        html = self.html_for([plan])
        self.assertIn("Approved and signed", html)
        self.assertIn('<img class="sig" alt="Signature" src="data:image/png;base64,', html)
        self.assertIn("Head Teacher", html)
        self.assertIn(self.head.user.email, html)
        self.assertNotIn("Not signed yet", html)
        self.assertIn("Pupils solve one-step equations.", html)
        self.assertIn("Week 3: Simple equations", html)
        self.assertIn("BrightGate", html)

    def test_unsigned_plans_are_stamped_and_say_why(self):
        waiting = self.plan(self.primary_maths)
        draft = self.plan(self.primary_maths, day=3, submit=False)
        returned = self.plan(self.primary_maths, weeks_ahead=1)
        self.decide(returned, "return", self.head, comment="Add a plenary.")
        html = self.html_for([waiting, draft, returned])
        self.assertEqual(html.count('<div class="stamp">Not signed yet</div>'), 3)
        self.assertIn("Waiting for signature.", html)
        self.assertIn("Not sent for signing yet.", html)
        self.assertIn("Add a plenary.", html)
        self.assertIn("3 plans · 0 signed · 3 not signed yet", html)

    def test_what_a_teacher_writes_cannot_break_the_page(self):
        plan = self.plan(self.primary_maths, objectives="<script>alert(1)</script> & more")
        html = self.html_for([plan])
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_a_week_holds_only_that_weeks_plans_oldest_first(self):
        monday = self.plan(self.primary_maths)
        wednesday = self.plan(self.jss_maths, day=3)
        self.plan(self.primary_maths, weeks_ahead=1)
        self.plan(self.primary_maths, day=3, who=self.teacher, submit=False)
        plans, title = plan_pdf.teacher_plans(self.teacher, week=self.monday + timedelta(days=2))
        self.assertEqual([p.id for p in plans][:1], [monday.id])
        self.assertIn(wednesday.id, [p.id for p in plans])
        self.assertEqual(len(plans), 3)
        self.assertIn("week of", title)

    def test_all_weeks_means_the_current_term_and_never_another_teachers_plans(self):
        self.plan(self.primary_maths)
        self.plan(self.primary_maths, weeks_ahead=2)
        plans, title = plan_pdf.teacher_plans(self.teacher)
        self.assertEqual(len(plans), 2)
        self.assertIn("First Term", title)
        with self.assertRaises(plan_pdf.NothingToPrint):
            plan_pdf.teacher_plans(self.other_teacher)

    @mock.patch("apps.designs.shared.html_to_pdf", side_effect=fake_pdf)
    def test_the_teacher_downloads_a_week_or_the_term(self, _pdf):
        self.plan(self.primary_maths)
        response = self.get("pdf/", self.teacher, {"week": self.monday.isoformat()})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertIn("Lesson plans for the week of", response["Content-Disposition"])
        response = self.get("pdf/", self.teacher, {"termId": str(self.term.id)})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.get("pdf/", self.teacher, {"week": "soon"}).status_code, 422)
        far = self.get("pdf/", self.teacher, {"week": (self.monday + timedelta(days=70)).isoformat()})
        self.assertEqual(far.json()["code"], "nothing_to_print")
        self.assertEqual(self.get("pdf/", self.teacher, {"termId": "nope"}).json()["code"], "nothing_to_print")
        self.assertEqual(self.get("pdf/", self.principal).status_code, 403)

    @mock.patch("apps.designs.shared.html_to_pdf", side_effect=fake_pdf)
    def test_a_signer_prints_one_plan_they_sign_and_nobody_else_does(self, _pdf):
        plan = self.plan(self.primary_maths)
        self.assertEqual(self.get(f"{plan.id}/pdf/", self.head).status_code, 200)
        self.assertEqual(self.get(f"{plan.id}/pdf/", self.teacher).status_code, 200)
        self.assertEqual(self.get(f"{plan.id}/pdf/", self.principal).status_code, 404)
        self.assertEqual(self.get(f"{plan.id}/pdf/", self.other_teacher).status_code, 404)

    @mock.patch("apps.designs.shared.html_to_pdf", side_effect=shared.RendererUnavailable("none"))
    def test_a_server_that_cannot_make_pdfs_says_so(self, _pdf):
        self.plan(self.primary_maths)
        response = self.get("pdf/", self.teacher, {"week": self.monday.isoformat()})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["code"], "pdf_unavailable")


class SignerWeekPdfTests(LessonPlansTestCase):
    """Whoever signs plans prints a whole week of them, from every teacher, class by class."""

    def setUp(self):
        super().setUp()
        self.head = self.head_teacher("primary")
        self.sign_with(self.head)
        self.sign_with(self.principal)
        self.primary_english = self.subject(self.primary, self.other_teacher, "English")

    def subject(self, academic_class, teacher, name):
        subject = Subject.objects.create(school=self.school, code=f"S{uuid.uuid4().hex[:5]}", name=name)
        class_subject = ClassSubject.objects.create(session=self.session, academic_class=academic_class,
                                                    subject=subject)
        self.teach(teacher, class_subject)
        self.topics[class_subject.id] = CurriculumTopic.objects.create(
            class_subject=class_subject, term=self.term, sequence=1, title="Reading aloud")
        for day in (1, 3):
            self.entries[(class_subject.id, day)] = TimetableEntry.objects.create(
                school=self.school, external_id=f"TT-{uuid.uuid4().hex[:8]}", term=self.term,
                class_subject=class_subject, day_of_week=day, period_number=day + 4,
                starts_at=time(11 + day, 0), ends_at=time(11 + day, 40),
            )
        return class_subject

    def week(self):
        maths = self.plan(self.primary_maths)
        english = self.plan(self.primary_english, day=3, who=self.other_teacher)
        self.plan(self.primary_maths, day=3, submit=False)  # a draft: not sent, so not theirs to see
        self.plan(self.jss_maths)  # Secondary: the principal's
        self.plan(self.primary_maths, weeks_ahead=1)  # the week after
        return maths, english

    def test_every_teachers_plans_of_their_stage_for_that_week(self):
        maths, english = self.week()
        plans, title = plan_pdf.signer_plans(self.head, week=self.monday + timedelta(days=4))
        self.assertEqual([plan.id for plan in plans], [maths.id, english.id])
        self.assertEqual(title, f"Lesson plans for the week of {self.monday.day} {self.monday:%B %Y}")
        plans, _ = plan_pdf.signer_plans(self.principal, week=self.monday)
        self.assertEqual([plan.class_subject.academic_class.name for plan in plans], ["JSS 1A"])

    def test_one_class_only_and_only_a_class_they_sign(self):
        self.week()
        plans, title = plan_pdf.signer_plans(self.principal, week=self.monday, class_id=str(self.jss.id))
        self.assertEqual(len(plans), 1)
        self.assertTrue(title.endswith(", JSS 1A"))
        with self.assertRaises(plan_pdf.NothingToPrint):
            plan_pdf.signer_plans(self.principal, week=self.monday, class_id=str(self.primary.id))
        with self.assertRaises(plan_pdf.NothingToPrint):
            plan_pdf.signer_plans(self.head, week=self.monday, class_id="nope")
        with self.assertRaises(plan_pdf.NothingToPrint):
            plan_pdf.signer_plans(self.head, week=self.monday + timedelta(days=21))

    def test_the_weeks_on_offer_newest_first_with_their_classes(self):
        maths, _ = self.week()
        self.decide(maths, "sign", self.head)
        weeks = plan_pdf.signer_weeks(self.head)
        self.assertEqual([week["week"] for week in weeks],
                         [(self.monday + timedelta(days=7)).isoformat(), self.monday.isoformat()])
        this = weeks[1]
        self.assertEqual((this["plans"], this["signed"]), (2, 1))
        self.assertEqual(this["classes"], [{"id": str(self.primary.id), "name": "Primary 5A", "section": "Primary",
                                            "plans": 2}])

    def test_the_first_page_names_each_plans_teacher(self):
        maths, english = self.week()
        rows = sorted(_rows(self.school).filter(id__in=[maths.id, english.id]), key=lambda plan: plan.lesson_date)
        html = plan_pdf.build(self.school, rows, title="Week", teachers=True)
        self.assertIn("<th>Subject</th><th>Teacher</th>", html)
        self.assertIn(self.other_teacher.user.email, html)
        self.assertNotIn("<th>Subject</th><th>Teacher</th>", plan_pdf.build(self.school, rows, title="Week"))

    @mock.patch("apps.designs.shared.html_to_pdf", side_effect=fake_pdf)
    def test_the_endpoints_are_for_signers_only(self, _pdf):
        self.week()
        response = self.get("signing/weeks/", self.head)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(response.json()["weeks"]), 2)
        response = self.get("signing/pdf/", self.head, {"week": self.monday.isoformat()})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertIn(b"<th>Subject</th><th>Teacher</th>", response.content)
        response = self.get("signing/pdf/", self.head, {"week": self.monday.isoformat(), "classId": str(self.primary.id)})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.get("signing/pdf/", self.head, {"week": "soon"}).status_code, 422)
        self.assertEqual(self.get("signing/pdf/", self.head).status_code, 422)
        far = self.get("signing/pdf/", self.head, {"week": (self.monday + timedelta(days=70)).isoformat()})
        self.assertEqual(far.json()["code"], "nothing_to_print")
        for nobody in (self.teacher, self.other_teacher, self.members["parent"]):
            self.assertEqual(self.get("signing/weeks/", nobody).status_code, 403)
            self.assertEqual(self.get("signing/pdf/", nobody, {"week": self.monday.isoformat()}).status_code, 403)


@unittest.skipUnless(shared.available(), "WeasyPrint is not installed here")
class RealPlanPdfTests(LessonPlansTestCase):
    def test_a_week_prints_with_a_contents_page_and_one_page_a_plan(self):
        from pypdf import PdfReader

        head = self.head_teacher("primary")
        self.sign_with(head)
        signed = self.plan(self.primary_maths)
        self.decide(signed, "sign", head)
        self.plan(self.primary_maths, day=3)
        plans, title = plan_pdf.teacher_plans(self.teacher, week=self.monday)
        data = plan_pdf.make(self.school, plans, title=title)
        self.assertTrue(data.startswith(b"%PDF"))
        pages = [page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages]
        self.assertEqual(len(pages), 3)
        self.assertIn("2 plans", pages[0])
        self.assertIn("APPROVED AND SIGNED", pages[1])
        self.assertIn("NOT SIGNED YET", pages[2])
        self.assertIn("Page 3 of 3", pages[2])

    def test_a_signers_week_from_two_teachers(self):
        from pypdf import PdfReader

        head = self.head_teacher("primary")
        other = SignerWeekPdfTests.subject(self, self.primary, self.other_teacher, "English")
        self.plan(self.primary_maths)
        self.plan(other, day=3, who=self.other_teacher)
        plans, title = plan_pdf.signer_plans(head, week=self.monday)
        data = plan_pdf.make(self.school, plans, title=title, teachers=True)
        pages = [page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages]
        self.assertEqual(len(pages), 3)
        self.assertIn("Teacher", pages[0])
        self.assertIn(self.other_teacher.user.email, pages[0])
