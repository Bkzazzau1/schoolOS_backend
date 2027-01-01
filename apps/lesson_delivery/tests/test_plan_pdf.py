"""Printing lesson plans: one week or every week of the term, signed ones with the signature, the rest stamped."""

import io
import unittest
from datetime import timedelta
from unittest import mock

from apps.designs import shared
from apps.lesson_delivery import plan_pdf
from apps.lesson_delivery.signing import _rows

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
