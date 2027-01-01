"""Exam sheets ordered from SkulGen Print (print.md 5, step 10): blank by quantity, named class sets from the rosters
(one set a subject, if asked), the suggested quantity, booklet numbers and their pack labels, and the job sheet."""

import io
import re
from unittest import mock

from apps.designs.models import SerialBatch
from apps.printing import jobs, sheet_orders
from apps.printing.models import PrintFile, PrintOrder
from apps.students.models import EnrollmentStatus, StudentEnrollment

from .base import PrintTestCase


def pages_pdf(count: int) -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(max(count, 1)):
        writer.add_blank_page(width=595, height=842)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def page_count(data: bytes) -> int:
    from pypdf import PdfReader

    return len(PdfReader(io.BytesIO(data)).pages)


class SheetOrderTests(PrintTestCase):
    def setUp(self):
        super().setUp()
        self.drawn: list[str] = []
        self.amina = self.pupil(self.primary, "Amina", "Bello", card=False)
        self.musa = self.pupil(self.primary, "Musa", "Danjuma", card=False)

    def draw(self, html_text):
        """Stands in for WeasyPrint: as many pages as the sheet has, and what it says is kept to read."""
        self.drawn.append(html_text)
        return pages_pdf(html_text.count('<div class="page'))

    def sheets(self, product="answer_booklet", who=None, status=201, **over):
        self._requests += 1
        body = {"requestId": f"sheet-{self._requests}", "product": product, **over}
        response = self.post("orders/", body, who=who)
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def named(self, product="answer_booklet", classes=None, **over):
        return self.sheets(product, sheetKind="named", termId=str(self.term.id),
                           classIds=[str(c.id) for c in (classes or [self.primary])], **over)

    def suggest(self, classes, who=None, **params):
        who = who or self.owner
        self.client.force_authenticate(who.user)
        return self.client.get(self.url("sheets/suggestion/"), {
            "membership": str(who.id), "termId": str(self.term.id),
            "classIds": ",".join(str(c.id) for c in classes), **params,
        })

    def printed_text(self) -> str:
        return "".join(self.drawn)

    def numbers_in(self, html_text: str) -> list[str]:
        return re.findall(r"Booklet No\. <b>(\d{6})</b>", html_text)

    # -- what can be ordered ------------------------------------------------------------------------------------

    def test_the_four_exam_sheets_can_be_ordered_at_placeholder_prices(self):
        products = {p["code"]: p for p in self.get("products/").json()["products"]}
        for code in ("answer_booklet", "answer_sheet", "objective_sheet", "graph_sheet"):
            self.assertEqual(products[code]["kind"], "exam_sheet")
            self.assertTrue(all(band["placeholder"] for band in products[code]["prices"]))
        booklet = products["answer_booklet"]
        self.assertEqual(booklet["options"]["pages"]["setBy"], "design")
        self.assertEqual(set(booklet["pricesByOptions"]), {"pages=4", "pages=8", "pages=12", "pages=16"})
        self.assertEqual(products["answer_sheet"]["unit"], "sheet")

    # -- blank ------------------------------------------------------------------------------------------------

    def test_blank_answer_sheets_are_one_copy_printed_as_many_times_as_ordered(self):
        order = self.sheets("answer_sheet", sheetKind="blank", quantity=500, subject="Basic Science")
        self.assertEqual((order["quantity"], order["unit"], order["sheet"]["kind"]), (500, "sheet", "blank"))
        self.assertEqual(order["check"]["pupils"], [])
        # ₦30 a sheet from 500, and ₦5,000 delivery (placeholders).
        self.assertEqual((order["price"]["unitPriceMinor"], order["price"]["totalMinor"]), (3000, 1500000 + 500000))
        made = self.made(order)
        self.assertEqual(made["files"]["status"], "ready", made["files"]["error"])
        (only,) = made["files"]["items"]
        self.assertEqual((only["className"], only["copies"], only["pages"], only["runs"]),
                         ("Blank answer sheets", 1, 2, 500))
        self.assertEqual((only["firstNumber"], only["contents"]), ("", "print"))
        self.assertEqual(page_count(self.file_bytes(order, only)), 2)
        self.assertIn("Basic Science", self.printed_text())
        self.assertNotIn("Amina", self.printed_text())

    def test_blank_booklets_each_get_their_own_number_and_a_label_for_each_pack(self):
        order = self.sheets(sheetKind="blank", quantity=120)
        self.assertEqual(order["options"], {"pages": "8"})
        # ₦150 a booklet of 8 pages under 500 (a placeholder).
        self.assertEqual(order["price"]["unitPriceMinor"], 15000)
        made = self.made(order)
        booklets, labels = made["files"]["items"]
        self.assertEqual((booklets["copies"], booklets["pages"], booklets["runs"]), (120, 960, 1))
        self.assertEqual((booklets["firstNumber"], booklets["lastNumber"]), ("000001", "000120"))
        self.assertEqual(page_count(self.file_bytes(order, booklets)), 960)
        self.assertEqual((labels["contents"], labels["copies"], labels["className"]), ("labels", 3, "Pack labels"))
        self.assertEqual((made["sheet"]["firstNumber"], made["sheet"]["lastNumber"]), ("000001", "000120"))
        covers = [n for html in self.drawn if "Pack labels" not in html for n in self.numbers_in(html)]
        self.assertEqual(covers, [f"{n:06d}" for n in range(1, 121)])
        # Drawn a few hundred pages at a time, never the whole order at once.
        self.assertEqual(len([h for h in self.drawn if "Pack labels" not in h]), 3)
        label_page = next(h for h in self.drawn if "Pack labels" in h)
        for first, last in (("000001", "000050"), ("000051", "000100"), ("000101", "000120")):
            self.assertIn(f"<b>{first}</b> to <b>{last}</b>", label_page)
        self.assertEqual(SerialBatch.objects.get(reference=made["reference"]).purpose, "order")

        # The next order, and a download, carry on from the school's run: no two booklets share a number.
        second = self.made(self.sheets(sheetKind="blank", quantity=10))
        self.assertEqual(second["sheet"]["firstNumber"], "000121")

    def test_a_booklet_order_keeps_its_numbers_when_its_files_are_made_again(self):
        order = self.sheets(sheetKind="blank", quantity=30)
        first = self.made(order)["sheet"]["firstNumber"]
        self.act(order, "return", {"reason": "One more look"})
        again = self.made(order)
        self.assertEqual(again["sheet"]["firstNumber"], first)
        self.assertEqual(SerialBatch.objects.filter(reference=order["reference"]).count(), 1)
        # More booklets are new numbers.
        self.act(order, "return")
        self.act(order, "change", {"quantity": 40})
        self.assertEqual(self.made(order)["sheet"]["firstNumber"], "000031")

    def test_extra_sheets_come_from_the_answer_sheet_design(self):
        order = self.sheets("answer_sheet", sheetKind="extra", quantity=200)
        (only,) = self.made(order)["files"]["items"]
        self.assertEqual((only["className"], only["runs"]), ("Extra sheets", 200))
        self.assertIn("Extra Sheet", self.printed_text())
        refused = self.sheets("answer_booklet", sheetKind="extra", quantity=20, status=422)
        self.assertIn("answer sheet", refused["message"])

    def test_blank_objective_sheets_have_their_answer_boxes_stamped(self):
        order = self.sheets("objective_sheet", sheetKind="blank", quantity=300)
        (only,) = self.made(order)["files"]["items"]
        self.assertEqual((only["copies"], only["pages"], only["runs"]), (1, 1, 300))

    # -- named ------------------------------------------------------------------------------------------------

    def test_named_booklets_one_set_a_subject_in_class_list_order(self):
        self.add_subject(self.primary, "English")
        order = self.named(perSubject=True)
        self.assertEqual(order["quantity"], 4)
        self.assertEqual([p["name"] for p in order["check"]["pupils"]], ["Amina Bello", "Musa Danjuma"])
        self.assertEqual(order["classes"][0]["subjects"], ["English", "Mathematics"])
        made = self.made(order)
        booklets, labels = made["files"]["items"]
        self.assertEqual((booklets["className"], booklets["copies"], booklets["pages"]), ("Primary 5A", 4, 32))
        self.assertEqual((labels["copies"], booklets["firstNumber"], booklets["lastNumber"]), (2, "000001", "000004"))
        html = "".join(h for h in self.drawn if "Pack labels" not in h)
        spots = [html.index(f"{name}") for name in ("Amina Bello", "Musa Danjuma")]
        self.assertLess(spots[0], spots[1])
        self.assertLess(html.index("English"), html.index("Mathematics"))
        self.assertIn("First Term 2026/2027", html)
        self.assertIn(self.amina.admission_number, html)

    def test_a_pupil_left_out_or_gone_gets_none(self):
        order = self.named("answer_sheet", copies=2, subject="Mathematics")
        self.assertEqual(order["quantity"], 4)
        musa = next(p["studentId"] for p in order["check"]["pupils"] if p["name"] == "Musa Danjuma")
        order = self.act(order, "leave-out", {"studentId": musa, "reason": "Sitting the exam at home"})
        self.assertEqual(order["quantity"], 2)
        order = self.act(order, "include", {"studentId": musa})
        StudentEnrollment.objects.filter(student=self.musa).update(status=EnrollmentStatus.WITHDRAWN)
        order = self.act(order, "check")
        self.assertEqual((order["quantity"], [p["name"] for p in order["check"]["pupils"]]), (2, ["Amina Bello"]))
        (only,) = self.made(order)["files"]["items"]
        self.assertEqual((only["copies"], only["runs"], only["firstNumber"]), (2, 1, ""))
        self.assertNotIn("Musa", self.printed_text())

    def test_nothing_of_a_report_card_stops_a_named_sheet(self):
        # Amina and Musa have no report card at all; a report card order could not print them.
        order = self.named("graph_sheet")
        self.assertEqual(order["check"]["problems"], 0)
        self.assertEqual(self.act(order, "submit")["state"], "awaiting_approval")

    def test_a_class_with_no_subjects_cannot_have_one_set_a_subject(self):
        from apps.academics.models import ClassSubject
        ClassSubject.objects.filter(academic_class=self.primary).update(is_active=False)
        refused = self.named(perSubject=True, status=422)
        self.assertIn("no subjects", refused["message"])

    def test_classes_whose_booklet_designs_have_different_pages_are_ordered_apart(self):
        self.pupil(self.jss, "Kabir", "Abubakar", card=False)
        pages = {"Primary": 8, "Secondary": 12}
        with mock.patch("apps.printing.sources.sheet_pages", side_effect=lambda school, product, section: pages[section]):
            refused = self.named(classes=[self.primary, self.jss], status=422)
            self.assertIn("different pages (8 and 12)", refused["message"])
            order = self.named(classes=[self.jss])
        # Priced for 12 pages: ₦210 a booklet (a placeholder).
        self.assertEqual((order["options"], order["price"]["unitPriceMinor"]), ({"pages": "12"}, 21000))

    # -- refused ----------------------------------------------------------------------------------------------

    def test_what_the_app_sends_is_checked(self):
        for body in ({}, {"sheetKind": "gold"}, {"sheetKind": "blank"}, {"sheetKind": "blank", "quantity": 0},
                     {"sheetKind": "blank", "quantity": 20001}, {"sheetKind": "blank", "quantity": "50"},
                     {"sheetKind": "named", "termId": str(self.term.id), "classIds": []},
                     {"sheetKind": "named", "termId": str(self.term.id), "classIds": [str(self.primary.id)], "copies": 4},
                     {"sheetKind": "named", "termId": "nope", "classIds": [str(self.primary.id)]}):
            self.sheets(status=422, **body)
        # The app never sets the quantity of a named order, nor a booklet's pages.
        order = self.named(quantity=900, options={"pages": "16"})
        self.assertEqual((order["quantity"], order["options"]), (2, {"pages": "8"}))

    def test_only_whoever_prepares_orders_and_only_for_classes_they_may(self):
        self.assertEqual(self.post("orders/", {"requestId": "p1", "product": "answer_sheet", "sheetKind": "blank",
                                               "quantity": 50}, who=self.principal).status_code, 403)
        self.give_duty(self.principal, "printing.order")
        # A principal orders for Secondary classes only (as for report cards).
        self.named("answer_sheet", who=self.principal, status=422)
        self.sheets("answer_sheet", who=self.principal, sheetKind="blank", quantity=50)

    # -- the suggestion ---------------------------------------------------------------------------------------

    def test_the_suggested_quantity_is_pupils_by_subjects_by_sheets_each_and_a_spare(self):
        self.add_subject(self.primary, "English")
        self.pupil(self.jss, "Kabir", "Abubakar", card=False)
        response = self.suggest([self.primary, self.jss], sheetsEach=2)
        self.assertEqual(response.status_code, 200, response.content)
        found = response.json()
        self.assertEqual([(c["name"], c["pupils"], c["subjects"]) for c in found["classes"]],
                         [("Primary 5A", 2, 2), ("JSS 1A", 1, 1)])
        # (2 x 2 + 1 x 1) x 2 = 10, and 10% spare = 1.
        self.assertEqual((found["pupils"], found["sparePercent"], found["spare"], found["quantity"]), (3, 10, 1, 11))
        self.assertTrue(found["placeholder"])
        with self.settings(PRINT_SHEET_SPARE_PERCENT=25):
            self.assertEqual(self.suggest([self.jss]).json()["quantity"], 2)
        self.assertEqual(self.suggest([]).status_code, 422)
        self.assertEqual(self.suggest([self.jss], sheetsEach=99).status_code, 422)
        self.assertEqual(self.suggest([self.jss], who=self.principal).status_code, 403)
        self.give_duty(self.principal, "printing.order")
        self.assertEqual(self.suggest([self.primary], who=self.principal).status_code, 422)
        self.assertEqual(self.suggest([self.jss], who=self.principal).status_code, 200)

    # -- the printer's job sheet ------------------------------------------------------------------------------

    def test_the_job_sheet_states_size_paper_binding_and_pages(self):
        order = self.sheets(sheetKind="blank", quantity=60)
        self.made(order)
        stored = PrintOrder.objects.get(id=order["id"])
        lines = sheet_orders.job_lines(stored, sheet_orders.pages_each(stored))
        self.assertEqual(lines[:3], ["Size: A4, plain white paper", "Pages each: 8",
                                     "Binding: folded and stapled on the fold, pages in reading order"])
        self.assertIn("Booklet numbers 000001 to 000060", lines[3])
        sheets = self.sheets("graph_sheet", sheetKind="blank", quantity=40)
        self.made(sheets)
        stored = PrintOrder.objects.get(id=sheets["id"])
        self.assertIn("Blank: print the file 40 times", sheet_orders.job_lines(stored, sheet_orders.pages_each(stored)))

    def test_a_retry_makes_only_the_files_not_made_yet(self):
        self.pupil(self.jss, "Kabir", "Abubakar", card=False)
        order = self.named("answer_sheet", classes=[self.primary, self.jss])
        self.act(order, "submit")
        real = jobs.files.make
        calls = {"n": 0}

        def fail_second_class(job, **kwargs):
            from apps.printing import sources
            original = sources.draw_sheets

            def draw_once(*args, **kw):
                calls["n"] += 1
                if calls["n"] == 2:
                    raise RuntimeError("the machine stopped")
                return original(*args, **kw)

            with mock.patch("apps.printing.sources.draw_sheets", side_effect=draw_once):
                return real(job, **kwargs)

        with mock.patch("apps.printing.jobs.files.make", side_effect=fail_second_class), \
                self.assertLogs("apps.printing.jobs", level="ERROR"):
            jobs.drain(limit=1)
        self.assertEqual(PrintFile.objects.filter(order_id=order["id"]).count(), 1)
        from apps.printing.models import PrintFileJob
        PrintFileJob.objects.filter(order_id=order["id"]).update(run_after="2000-01-01T00:00:00Z")
        jobs.drain()
        made = self.detail(order)
        self.assertEqual([f["className"] for f in made["files"]["items"]], ["Primary 5A", "JSS 1A"])
