"""Exam sheets (print.md 5): answer booklets, answer and extra sheets, objective sheets and graph sheets
(sheet_format.py, sheet_html.py, sheets.py, serials.py, stamp.py and the endpoints in document_views.py).

These tests stand in for WeasyPrint: each PDF "drawn" has as many blank pages as the HTML has sheet pages, so page
counts and stamping are real. test_sheets_pdf.py draws real PDFs where WeasyPrint runs.
"""

import io
import re
from datetime import timedelta
from unittest import mock

from django.test import SimpleTestCase
from django.utils import timezone

from apps.academics.models import AcademicClass, AcademicSession, AcademicTerm, EnrollmentAcademicContext
from apps.core.errors import Rejected
from apps.designs import format as design_format, serials, sheet_html, sheets, stamp
from apps.designs.look import Look
from apps.designs.models import SerialBatch
from apps.students.models import EnrollmentStatus, Student, StudentEnrollment
from apps.sync.models import SyncRecord

from .base import PUBLISHED, DesignsTestCase, SOUTH

LOOK = Look(
    school_name="BrightGate <Academy>", motto="Knowledge is light", address="4 Ahmadu Bello Way", contacts=("0803",),
    main="#2140AC", accent="#A8F0C8", logo=None, watermark_logo=None, signatures=(), fingerprint="f",
)
PUPIL = sheet_html.Pupil("Ƙasimu Ọlásùnkànmí <b>Bello</b>", "SKG/2026/0001", "JSS 2 Gold")


def sheet(product, template="classic", **settings):
    return design_format.normalize({"format": 1, "product": product, "template": template, "settings": settings})


def page_count(html_text: str) -> int:
    return len(re.findall(r'<div class="page[ "]', html_text))


def pages_pdf(count: int) -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(max(count, 1)):
        writer.add_blank_page(width=595, height=842)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def pdf_pages(data: bytes) -> int:
    from pypdf import PdfReader

    return len(PdfReader(io.BytesIO(data)).pages)


class SheetFormatTests(SimpleTestCase):
    def test_every_sheet_starts_from_its_templates_defaults(self):
        self.assertEqual(sheet("answer_booklet")["settings"]["pages"], 8)
        self.assertEqual(sheet("answer_sheet")["settings"]["marksTable"], 0)
        self.assertEqual(sheet("objective_sheet")["settings"]["questions"], 50)
        self.assertEqual(sheet("graph_sheet")["settings"]["grid"], "2mm")
        self.assertEqual(sheet("objective_sheet", "clean")["template"], "clean")

    def test_what_a_sheet_may_be_set_to(self):
        self.assertEqual(sheet("answer_booklet", pages=16, marksTable=20)["settings"]["pages"], 16)
        self.assertEqual(sheet("objective_sheet", questions=200, options="ABCDE")["settings"]["options"], "ABCDE")
        for product, settings in (
            ("answer_booklet", {"pages": 5}), ("answer_booklet", {"marksTable": 21}), ("answer_sheet", {"marksTable": 11}),
            ("objective_sheet", {"questions": 201}), ("objective_sheet", {"questions": 4}),
            ("objective_sheet", {"options": "ABC"}), ("graph_sheet", {"grid": "3mm"}), ("answer_sheet", {"ruling": "tiny"}),
            ("answer_booklet", {"show": {}}), ("graph_sheet", {"pages": 8}), ("answer_booklet", {"signatures": []}),
            ("answer_sheet", {"instructions": "x" * 601}), ("answer_sheet", {"margin": "yes"}),
        ):
            with self.subTest(product=product, settings=settings), self.assertRaises(Rejected):
                sheet(product, **settings)

    def test_a_sheet_must_ask_whose_it_is(self):
        with self.assertRaises(Rejected):
            sheet("answer_sheet", candidate={"name": False, "admissionNumber": False})
        self.assertFalse(sheet("answer_sheet", candidate={"name": False})["settings"]["candidate"]["name"])

    def test_a_report_card_setting_is_not_a_sheet_setting(self):
        with self.assertRaises(Rejected):
            design_format.normalize({"format": 1, "product": "report_card", "template": "classic",
                                     "settings": {"pages": 8}})


class SheetHtmlTests(SimpleTestCase):
    def draw(self, design, copies=None, fill=sheet_html.Fill()):
        return sheet_html.build(design, LOOK, copies or [sheet_html.Copy()], fill)

    def test_each_sheet_has_exactly_its_pages(self):
        self.assertEqual(page_count(self.draw(sheet("answer_booklet"))), 8)
        self.assertEqual(page_count(self.draw(sheet("answer_booklet", pages=16))), 16)
        self.assertEqual(page_count(self.draw(sheet("answer_sheet"))), 2)
        self.assertEqual(page_count(self.draw(sheet("graph_sheet"))), 1)
        self.assertEqual(page_count(self.draw(sheet("objective_sheet", questions=100))), 1)
        self.assertEqual(page_count(self.draw(sheet("objective_sheet", questions=101))), 2)
        two = [sheet_html.Copy(PUPIL, "000001"), sheet_html.Copy(PUPIL, "000002")]
        self.assertEqual(page_count(self.draw(sheet("answer_booklet", pages=4), two)), 8)
        for design in (sheet("answer_booklet"), sheet("objective_sheet", questions=150)):
            self.assertEqual(sheet_html.pages_per_copy(design), page_count(self.draw(design)))

    def test_a_named_copy_prints_whose_it_is_and_a_blank_one_nothing(self):
        fill = sheet_html.Fill(term="First Term 2026/2027", subject="Mathematics", class_name="JSS 2 Gold")
        named = self.draw(sheet("answer_booklet"), [sheet_html.Copy(PUPIL, "000123")], fill)
        self.assertIn("Ƙasimu Ọlásùnkànmí &lt;b&gt;Bello&lt;/b&gt;", named)
        self.assertNotIn("<b>Bello</b>", named)
        for text in ("SKG/2026/0001", "JSS 2 Gold", "First Term 2026/2027", "Mathematics", "Booklet No. <b>000123</b>"):
            self.assertIn(text, named)
        self.assertIn("BrightGate &lt;Academy&gt;", named)
        blank = self.draw(sheet("answer_booklet"))
        self.assertNotIn("SKG/2026/0001", blank)
        self.assertIn('Booklet No. <span class="empty">', blank)

    def test_the_designs_boxes_and_parts_are_left_out_when_off(self):
        design = sheet("answer_booklet", candidate={"subject": False, "date": False}, marksTable=0,
                       signatureLines={"invigilator": False, "examiner": False}, instructions="", footer="Good luck")
        page = self.draw(design)
        for gone in (">Subject<", ">Date<", "For the examiner only", "Invigilator", "Examiner's signature", "Instructions"):
            self.assertNotIn(gone, page)
        self.assertIn("Good luck", page)
        table = self.draw(sheet("answer_booklet", marksTable=12))
        self.assertIn("<th>12</th>", table)
        self.assertEqual(table.count("<th>Total</th>"), 1)

    def test_an_extra_sheet_asks_for_the_booklet_number(self):
        page = self.draw(sheet("answer_sheet"), fill=sheet_html.Fill(extra=True))
        self.assertIn("Extra Sheet", page)
        self.assertIn(">Booklet No.<", page)
        self.assertNotIn(">Subject<", page)

    def test_objective_rows_are_fixed_by_the_question_number_alone(self):
        fifty, two_hundred = sheet_html.objective_layout(50, "ABCD"), sheet_html.objective_layout(200, "ABCD")
        self.assertEqual(fifty[0], two_hundred[0][:50])
        self.assertEqual(len(two_hundred), 2)
        self.assertEqual(two_hundred[1][0][0], 101)
        self.assertEqual((two_hundred[1][0][1], two_hundred[1][0][2]), (two_hundred[0][0][1], two_hundred[0][0][2]))
        # question 26 starts the second column, at the top
        self.assertEqual(fifty[0][25][2], 0)
        self.assertGreater(fifty[0][25][1], 0)

    def test_an_objective_sheet_for_a_paper_has_the_papers_questions_and_options(self):
        design = sheet("objective_sheet", questions=50, options="ABCD")
        fill = sheet_html.Fill(questions=40, options="ABCDE", paper_title="First Term Examination")
        page = self.draw(design, fill=fill)
        self.assertIn('<span class="n">40</span>', page)
        self.assertNotIn('<span class="n">41</span>', page)
        self.assertIn('<span class="o">E</span>', page)
        self.assertIn("out of 40", page)
        self.assertIn("First Term Examination", page)
        without = self.draw(design, fill=sheet_html.Fill(answers=False))
        self.assertNotIn('class="q"', without)
        self.assertNotIn('class="corner"', without)
        answers = sheet_html.answers_only(design, LOOK, fill)
        self.assertEqual(answers.count('class="corner"'), 4)
        self.assertNotIn("BrightGate", answers)

    def test_a_watermark_and_a_sample_notice(self):
        self.assertIn('class="words">BrightGate', self.draw(sheet("graph_sheet", watermark="schoolName")))
        self.assertIn(">SAMPLE<", self.draw(sheet("graph_sheet"), fill=sheet_html.Fill(sample=True)))
        self.assertNotIn(">SAMPLE<", self.draw(sheet("graph_sheet")))


class StampTests(SimpleTestCase):
    def test_each_page_gets_its_stamp_and_the_file_holds_it_once(self):
        from pypdf import PdfReader, PdfWriter

        writer = PdfWriter()
        writer.add_blank_page(width=595, height=842)
        writer.add_blank_page(width=595, height=842)
        out = io.BytesIO()
        writer.write(out)
        data = stamp.stamped(pages_pdf(6), out.getvalue(), [0, 1, 0, 1, 0, -1])
        reader = PdfReader(io.BytesIO(data))
        self.assertEqual(len(reader.pages), 6)
        names = [sorted((page["/Resources"].get("/XObject") or {}).keys()) for page in reader.pages]
        self.assertEqual(names, [["/SkulGenStamp0"], ["/SkulGenStamp1"], ["/SkulGenStamp0"], ["/SkulGenStamp1"],
                                 ["/SkulGenStamp0"], []])
        first = reader.pages[0]["/Resources"]["/XObject"].raw_get("/SkulGenStamp0")
        third = reader.pages[2]["/Resources"]["/XObject"].raw_get("/SkulGenStamp0")
        self.assertEqual(first.idnum, third.idnum)
        self.assertIn(b"/SkulGenStamp0 Do", reader.pages[0].get_contents().get_data())


class SerialTests(DesignsTestCase):
    def test_numbers_go_up_and_never_repeat_within_a_school(self):
        first = serials.allocate(self.school, "answer_booklet", 3, purpose="download")
        second = serials.allocate(self.school, "answer_booklet", 2, purpose="order", reference="ORD-1")
        self.assertEqual(first + second, ["000001", "000002", "000003", "000004", "000005"])
        self.assertEqual(serials.allocate(self.other_school, "answer_booklet", 1, purpose="download"), ["000001"])
        runs = list(SerialBatch.objects.filter(school=self.school).order_by("first").values_list("first", "last", "purpose"))
        self.assertEqual(runs, [(1, 3, "download"), (4, 5, "order")])
        self.assertEqual(serials.allocate(self.school, "answer_booklet", 0, purpose="download"), [])
        self.assertEqual(serials.text(1234567), "1234567")


class SheetEndpointTests(DesignsTestCase):
    def setUp(self):
        super().setUp()
        today = timezone.localdate()
        self.session = AcademicSession.objects.create(
            school=self.school, code="2026", name="2026/2027", starts_on=today - timedelta(days=30),
            ends_on=today + timedelta(days=300),
        )
        self.term = AcademicTerm.objects.create(
            session=self.session, code="t1", name="First Term", sequence=1, starts_on=today - timedelta(days=10),
            ends_on=today + timedelta(days=50),
        )
        self.jss = AcademicClass.objects.create(school=self.school, code="JSS1A", name="JSS 1A", section="Secondary",
                                                level_order=7, campus_id=SOUTH)
        self.primary = AcademicClass.objects.create(school=self.school, code="P5A", name="Primary 5A",
                                                    section="Primary", level_order=5)
        self.zainab = self.pupil(self.jss, "Zainab", "Umar")
        self.adamu = self.pupil(self.jss, "Adamu", "Bello")
        self.left = self.pupil(self.jss, "Musa", "Garba", status=EnrollmentStatus.WITHDRAWN)
        self.pupil(self.primary, "Ada", "Obi")
        self.drawn: list[str] = []
        for patch in (mock.patch("apps.designs.pdf.available", return_value=True),
                      mock.patch("apps.designs.pdf.html_to_pdf", side_effect=self.fake)):
            patch.start()
            self.addCleanup(patch.stop)

    def pupil(self, academic_class, first, surname, status=EnrollmentStatus.ACTIVE):
        number = Student.objects.filter(school=self.school).count() + 1
        student = Student.objects.create(school=self.school, student_code=f"STU-{number:04d}",
                                         admission_number=f"ADM-{number:04d}", first_name=first, surname=surname)
        enrollment = StudentEnrollment.objects.create(
            school=self.school, student=student, academic_section=academic_class.section,
            class_name=academic_class.name, status=status, is_billable=True,
            started_at=timezone.now() - timedelta(days=10),
        )
        EnrollmentAcademicContext.objects.create(enrollment=enrollment, session=self.session,
                                                 academic_class=academic_class, entry_term=self.term, source="test")
        return student

    def fake(self, html_text):
        self.drawn.append(html_text)
        return pages_pdf(page_count(html_text))

    def sheets(self, product, who=None, **query):
        params = "&".join(f"{key}={value}" for key, value in query.items())
        return self.call("get", f"sheets/{product}/pdf/?{params}", who=who)

    def named(self, product="answer_booklet", who=None, **query):
        return self.sheets(product, who=who, kind="named", termId=self.term.id, classId=self.jss.id, **query)

    def test_a_named_class_set_is_one_copy_for_every_pupil_still_in_the_class(self):
        response = self.named(subject="Mathematics")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(pdf_pages(response.content), 16)
        self.assertEqual(response["X-Sheet-Pages"], "16")
        page = self.drawn[-1]
        self.assertLess(page.index("Adamu"), page.index("Zainab"))
        self.assertNotIn("Musa", page)
        self.assertNotIn("ADM-0003", page)
        self.assertNotIn("ADM-0004", page)
        for text in ("ADM-0001", "ADM-0002", "JSS 1A", "First Term 2026/2027", "Mathematics"):
            self.assertIn(text, page)
        self.assertEqual(response["X-Booklet-Numbers"], "000001-000002")
        self.assertIn("Booklet No. <b>000001</b>", page)
        again = self.named()
        self.assertEqual(again["X-Booklet-Numbers"], "000003-000004")
        batch = SerialBatch.objects.filter(school=self.school).order_by("first").first()
        self.assertEqual((batch.count, batch.purpose, batch.class_id, batch.created_by_id),
                         (2, "download", str(self.jss.id), self.owner.id))
        self.assertIn("Mathematics", response["Content-Disposition"])

    def test_copies_each_come_together_and_are_limited(self):
        response = self.named("answer_sheet", copies=2)
        self.assertEqual(pdf_pages(response.content), 8)
        page = self.drawn[-1]
        self.assertEqual(page.count("ADM-0002"), 4)  # two copies, each with the number on both sides' boxes or strip
        self.assertFalse(response.has_header("X-Booklet-Numbers"))
        self.assertFalse(SerialBatch.objects.exists())
        self.assertEqual(self.named("answer_sheet", copies=4).status_code, 422)
        self.assertEqual(self.named("answer_sheet", copies="two").status_code, 422)

    def test_blank_sheets_have_nobody_on_them_and_no_numbers(self):
        response = self.sheets("answer_booklet", kind="blank", subject="Basic Science")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(pdf_pages(response.content), 8)
        self.assertNotIn("ADM-", self.drawn[-1])
        self.assertIn("Basic Science", self.drawn[-1])
        self.assertFalse(SerialBatch.objects.exists())
        self.assertEqual(pdf_pages(self.sheets("graph_sheet").content), 1)
        extra = self.sheets("answer_sheet", kind="extra")
        self.assertIn("Extra Sheet", self.drawn[-1])
        self.assertIn("Extra Sheet", extra["Content-Disposition"])
        self.assertEqual(self.sheets("graph_sheet", kind="extra").status_code, 422)
        self.assertEqual(self.sheets("report_card").status_code, 422)
        self.assertEqual(self.sheets("answer_sheet", kind="all").status_code, 422)

    def test_objective_sheets_are_stamped_with_their_answer_boxes(self):
        self.publish("objective_sheet", {"questions": 150, "options": "ABCDE"})
        response = self.named("objective_sheet")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(pdf_pages(response.content), 4)
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(response.content))
        stamps = [sorted(page["/Resources"]["/XObject"].keys()) for page in reader.pages]
        self.assertEqual(stamps, [["/SkulGenStamp0"], ["/SkulGenStamp1"]] * 2)
        base, answers = self.drawn[-2:]
        self.assertNotIn('class="q"', base)
        self.assertIn('<span class="n">150</span>', answers)

    def test_who_may_make_named_sheets(self):
        self.assertEqual(self.named(who=self.members["principal"]).status_code, 200)
        primary = self.sheets("answer_sheet", who=self.members["principal"], kind="named", termId=self.term.id,
                              classId=self.primary.id)
        self.assertEqual(primary.status_code, 422)
        for role in ("teacher", "parent", "student", "accountant"):
            self.assertEqual(self.named(who=self.members[role]).status_code, 403, role)
        admin = self.members["administrator"]
        self.limit(admin, "CAMPUS-NORTH")
        self.assertEqual(self.named(who=admin).status_code, 422)
        self.assertEqual(self.sheets("answer_sheet", kind="named", termId="nope", classId=self.jss.id).status_code, 422)
        self.assertEqual(self.sheets("answer_sheet", kind="named", termId=self.term.id, classId="nope").status_code, 422)
        self.assertEqual(self.sheets("answer_sheet", kind="named", termId=self.term.id,
                                     classId=self.primary.id).status_code, 200)

    def test_a_class_with_nobody_left_has_no_named_sheets(self):
        empty = AcademicClass.objects.create(school=self.school, code="SS3A", name="SS 3A", section="Secondary",
                                             level_order=12)
        response = self.sheets("answer_sheet", kind="named", termId=self.term.id, classId=empty.id)
        self.assertEqual(response.status_code, 422)
        self.assertIn("nobody", response.json()["message"])

    def test_a_sections_own_design_is_used_for_its_classes(self):
        self.publish("answer_booklet", {"title": "JSS Booklet"}, section="secondary")
        self.publish("answer_booklet", {"title": "School Booklet"})
        self.named()
        self.assertIn("JSS Booklet", self.drawn[-1])
        self.sheets("answer_booklet", kind="named", termId=self.term.id, classId=self.primary.id)
        self.assertIn("School Booklet", self.drawn[-1])
        self.sheets("answer_booklet", section="secondary")
        self.assertIn("JSS Booklet", self.drawn[-1])

    def test_a_download_too_big_is_refused_before_any_number_is_used(self):
        with mock.patch.object(sheets, "MAX_PAGES", 10):
            response = self.named()
        self.assertEqual(response.status_code, 422)
        self.assertIn("16 pages", response.json()["message"])
        self.assertFalse(SerialBatch.objects.exists())

    def test_a_server_that_cannot_make_pdfs_says_so_and_uses_no_numbers(self):
        with mock.patch("apps.designs.pdf.available", return_value=False):
            response = self.named()
        self.assertEqual(response.status_code, 503)
        self.assertFalse(SerialBatch.objects.exists())

    def test_a_sheet_design_is_previewed_with_a_sample_pupil(self):
        body = {"design": {"format": 1, "product": "answer_booklet", "template": "clean", "settings": {"pages": 4}}}
        response = self.call("post", "preview/", body=body)
        self.assertEqual(response.status_code, 200, response.content)
        page = self.drawn[-1]
        self.assertIn("Booklet No. <b>000123</b>", page)
        self.assertIn(">SAMPLE<", page)
        self.assertEqual(pdf_pages(response.content), 4)
        self.assertFalse(SerialBatch.objects.exists())
        body = {"design": {"format": 1, "product": "objective_sheet", "template": "classic"}}
        self.assertEqual(pdf_pages(self.call("post", "preview/", body=body).content), 1)

    def test_sheet_templates_are_listed_with_their_defaults(self):
        found = self.call("get", "templates/").json()
        self.assertIn("answer_booklet", found["products"])
        keys = {(t["product"], t["key"]) for t in found["templates"]}
        self.assertTrue({("objective_sheet", "classic"), ("graph_sheet", "clean"), ("report_card", "classic")} <= keys)
        self.assertEqual(found["limits"]["sheets"]["bookletPages"], [4, 8, 12, 16])

    def test_sheet_drafts_sync_and_publish_like_report_cards(self):
        document = {"format": 1, "product": "graph_sheet", "template": "clean",
                    "settings": {"grid": "5mm", "header": {"logo": False}}}
        self.ok(self.save_design("graph_sheet", document))
        self.rejected(self.save_design("graph_sheet:secondary", {**document, "product": "answer_sheet"}))
        response = self.call("post", "graph_sheet/publish/")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["version"]["design"]["settings"]["grid"], "5mm")

    # -- helpers --------------------------------------------------------------------------------------------------

    def publish(self, product, settings, section=None):
        design_id = f"{product}:{section}" if section else product
        document = {"format": 1, "product": product, "template": "classic",
                    "settings": {"header": {"logo": False}, **settings}}
        self.ok(self.save_design(design_id, document))
        response = self.call("post", f"{design_id}/publish/")
        self.assertIn(response.status_code, (200, 201), response.content)
        self.assertTrue(SyncRecord.objects.filter(school=self.school, entity_type=PUBLISHED, entity_id=design_id).exists())
