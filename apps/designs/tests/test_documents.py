"""Printed report cards (apps/designs/report_card_html.py, issuing.py, document_views.py, web.py).

These tests stand in for WeasyPrint (pdf.html_to_pdf returns a small fake PDF of the HTML), so they run on any
machine; test_pdf.py draws real PDFs where WeasyPrint is installed.
"""

import dataclasses
import shutil
import tempfile
from datetime import datetime, timezone as dt_timezone
from unittest import mock

from django.test import SimpleTestCase, override_settings

from apps.designs import format as design_format, issuing, report_card_html, sample, sources
from apps.designs.look import Look, Signature
from apps.designs.models import IssuedDocument
from apps.media.models import MediaAuditEvent

from .base import DesignsTestCase, design

LOOK = Look(
    school_name="BrightGate <Academy>", motto="Knowledge is light", address="4 Ahmadu Bello Way", contacts=("0803",),
    main="#2140AC", accent="#A8F0C8", logo=None, watermark_logo=None,
    signatures=(Signature("Principal", "signature", None),), fingerprint="f",
)


def html(card=None, **settings):
    document = design_format.normalize(design(**settings))
    return report_card_html.build(document, LOOK, card or sample.report_card())


def card(**changes):
    return dataclasses.replace(sample.report_card(), **changes)


class ReportCardHtmlTests(SimpleTestCase):
    def test_every_subject_and_result_is_printed_as_the_card_holds_it(self):
        page = html()
        for line in sample.report_card().subjects:
            self.assertIn(line.subject, page)
        self.assertIn("24/30", page)
        self.assertIn("52/70", page)
        self.assertIn("Ƙasimu Ọlásùnkànmí Ɓello-Ɗanjuma Adébáyọ̀", page)
        self.assertIn("3 of 42", page)
        self.assertIn("96%", page)

    def test_the_designs_labels_are_used_and_hidden_parts_are_left_out(self):
        page = html(labels={"ca": "Ƙimar CA", "teacherComment": "Form master"},
                    show={"position": False, "attendance": False, "admissionNumber": False, "gradingKey": False})
        self.assertIn("Ƙimar CA", page)
        self.assertIn("Form master", page)
        for hidden in ("3 of 42", "96%", "SKG/2026/0001", "70-100"):
            self.assertNotIn(hidden, page)

    def test_ca_and_exam_columns_only_when_the_card_has_them(self):
        whole = tuple(dataclasses.replace(s, ca_score=None, ca_maximum=None, exam_score=None, exam_maximum=None)
                      for s in sample.report_card().subjects)
        page = html(card(subjects=whole))
        self.assertNotIn(">CA<", page)
        self.assertIn(">76%<", page)
        self.assertIn(">CA<", html())

    def test_a_card_not_released_says_so_and_a_preview_says_it_is_a_sample(self):
        self.assertIn("NOT YET RELEASED - SUBMITTED", html(card(state="submitted")))
        self.assertNotIn("NOT YET RELEASED", html())
        document = design_format.normalize(design())
        self.assertIn("SAMPLE", report_card_html.build(document, LOOK, sample.report_card(), sample=True))

    def test_nothing_on_the_card_can_become_markup(self):
        page = html(card(student_name="<script>alert(1)</script>"), title="<b>Report</b>")
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("BrightGate &lt;Academy&gt;", page)

    def test_subjects_named_first_come_first_then_the_designs_order(self):
        ordered = report_card_html.ordered_subjects(
            sample.report_card().subjects,
            design_format.normalize(design(subjectsFirst=["mathematics", "French"], subjectOrder="alphabetical"))["settings"],
        )
        names = [s.subject for s in ordered]
        self.assertEqual(names[:3], ["Mathematics", "French", "Agricultural Science"])
        self.assertEqual(names[2:], sorted(names[2:], key=str.casefold))

    def test_marks_round_like_the_app(self):
        self.assertEqual(report_card_html.format_mark(72.25), "72.3")
        self.assertEqual(report_card_html.format_mark(72.0), "72")
        self.assertEqual(report_card_html.format_mark(9.95), "10")

    def test_dates_are_the_schools_own_day(self):
        # 23:30 in UTC is already the next day in Nigeria.
        late = html(card(released_at="2026-12-17T23:30:00+00:00"))
        self.assertIn("18 December 2026", late)
        self.assertNotIn("17 December 2026", late)

    def test_initials_keep_their_marks(self):
        self.assertEqual(issuing.initials("Ƙasimu Ọlásùnkànmí Bello-Ɗanjuma"), "Ƙ. Ọ. B. Ɗ.")
        self.assertEqual(issuing.initials("  amina   bello "), "A. B.")


def fake_pdf(html_text):
    return b"%PDF-1.7 fake " + str(len(html_text)).encode()


@override_settings(MEDIA_STORAGE_BACKEND="local", DOCUMENT_CHECKS_PER_HOUR=1000)
class IssuingTests(DesignsTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._root = tempfile.mkdtemp(prefix="skulgen_designs_test_")
        cls._root_override = override_settings(MEDIA_LOCAL_ROOT=cls._root)
        cls._root_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._root_override.disable()
        shutil.rmtree(cls._root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.cards = {"RC-1": card(id="RC-1", student_name="Amina Bello", section="Primary")}
        self.seen_by = {"RC-1": {"proprietor", "parent"}}
        patches = (
            mock.patch.object(sources, "report_card", side_effect=self.read),
            mock.patch("apps.designs.pdf.available", return_value=True),
            mock.patch("apps.designs.pdf.html_to_pdf", side_effect=fake_pdf),
        )
        self.rendered = []
        for patch in patches:
            started = patch.start()
            self.addCleanup(patch.stop)
            if patch.attribute == "html_to_pdf":
                self.renderer = started

    def read(self, membership, card_id):
        found = self.cards.get(card_id)
        return found if found is not None and membership.role in self.seen_by.get(card_id, set()) else None

    def download(self, card_id="RC-1", who=None):
        return self.call("get", f"report-cards/{card_id}/pdf/", who=who or self.owner)

    def last_html(self):
        return self.renderer.call_args[0][0]

    def test_a_released_card_is_issued_once_with_a_qr_code_that_checks_it(self):
        first = self.download()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first["Content-Type"], "application/pdf")
        self.assertIn('filename="Report Card - Amina Bello - First Term.pdf"', first["Content-Disposition"])
        document = IssuedDocument.objects.get()
        self.assertEqual((document.subject_id, document.subject_version, document.initials), ("RC-1", 1, "A. B."))
        self.assertEqual((document.session, document.term, document.status), ("2026/2027", "First Term", "valid"))
        self.assertGreaterEqual(len(document.token), 22)
        self.assertNotIn("RC-1", document.token)
        self.assertIn("data:image/svg+xml", self.last_html())
        self.assertNotIn("passport", document.data)

        again = self.download(who=self.members["parent"])
        self.assertEqual(again.content, first.content)
        self.assertEqual(IssuedDocument.objects.count(), 1)
        self.assertEqual(self.renderer.call_count, 1, "the second copy comes from the frozen file")

    def test_a_corrected_card_is_issued_again_and_the_old_copy_is_replaced(self):
        self.download()
        old = IssuedDocument.objects.get()
        self.cards["RC-1"] = dataclasses.replace(self.cards["RC-1"], version=2)
        self.download()
        old.refresh_from_db()
        self.assertEqual(old.status, "replaced")
        self.assertEqual(IssuedDocument.objects.get(subject_version=2).status, "valid")

    def test_a_new_design_or_look_issues_a_new_copy_and_the_old_one_stays_genuine(self):
        self.download()
        self.save_kit()
        self.print_logo(width=600)
        self.ok(self.save_design(document=design(title="Terminal Report")))
        self.assertEqual(self.call("post", "report_card/publish/").status_code, 201)
        self.download()
        self.assertEqual(IssuedDocument.objects.count(), 2)
        self.assertEqual(set(IssuedDocument.objects.values_list("status", flat=True)), {"valid"})
        newest = IssuedDocument.objects.get(design_version__isnull=False)
        self.assertEqual((newest.design_version.number, newest.design["settings"]["title"]), (1, "Terminal Report"))
        self.assertIn("Terminal Report", self.last_html())

    def test_a_sections_own_design_is_used_for_its_cards(self):
        self.save_kit()
        self.print_logo(width=600)
        for design_id, title in (("report_card", "School card"), ("report_card:primary", "Primary card")):
            self.ok(self.save_design(design_id, document=design(title=title)))
            self.assertEqual(self.call("post", f"{design_id}/publish/").status_code, 201)
        self.download()
        self.assertIn("Primary card", self.last_html())
        self.cards["RC-2"] = card(id="RC-2", section="Senior Secondary")
        self.seen_by["RC-2"] = {"proprietor"}
        self.download("RC-2")
        self.assertIn("School card", self.last_html())

    def test_a_card_not_released_is_drawn_with_its_notice_and_nothing_is_kept(self):
        self.cards["RC-1"] = dataclasses.replace(self.cards["RC-1"], state="reviewed")
        self.assertEqual(self.download().status_code, 200)
        self.assertIn("NOT YET RELEASED - REVIEWED", self.last_html())
        self.assertNotIn("data:image/svg+xml", self.last_html())
        self.assertFalse(IssuedDocument.objects.exists())

    def test_whoever_may_not_see_the_card_cannot_print_it(self):
        for who in (self.members["teacher"], self.members["accountant"]):
            self.assertEqual(self.download(who=who).status_code, 404)
        self.assertEqual(self.download("RC-404").status_code, 404)
        self.assertEqual(self.call("get", "report-cards/RC-1/pdf/", who=self.other_owner).status_code, 403)
        self.assertFalse(IssuedDocument.objects.exists())

    def test_a_server_that_cannot_make_pdfs_says_so(self):
        with mock.patch("apps.designs.pdf.available", return_value=False):
            response = self.download()
        self.assertEqual((response.status_code, response.json()["code"]), (503, "pdf_unavailable"))

    def test_every_printed_signature_is_recorded_on_its_picture(self):
        self.save_kit()
        self.print_logo(width=600)
        picture = self.mark_picture()
        self.ok(self.save_design(document=design(signatures=[{"markId": "principal", "caption": "Principal"}])))
        self.call("post", "report_card/publish/")
        with mock.patch("apps.designs.look._read", return_value=_png()):
            self.download(who=self.members["parent"])
        event = MediaAuditEvent.objects.get(kind="printed_on_document", object_id=str(picture.id))
        self.assertEqual((event.actor_id, event.detail["document"]), (self.members["parent"].id, str(IssuedDocument.objects.get().id)))

    def test_a_preview_uses_a_sample_pupil_and_the_schools_look(self):
        response = self.call("post", "preview/", body={"design": design("clean", title="Our Report")})
        self.assertEqual(response.status_code, 200)
        page = self.last_html()
        self.assertIn("SAMPLE", page)
        self.assertIn("Our Report", page)
        self.assertIn("BrightGate", page)
        self.assertEqual(self.call("post", "preview/", body={"design": design(fontSize=4)}).status_code, 422)
        for role in ("teacher", "parent"):
            self.assertEqual(self.call("post", "preview/", who=self.members[role], body={"design": design()}).status_code, 403)
        self.assertFalse(IssuedDocument.objects.exists())

    # -- the QR check --------------------------------------------------------------------------------------------

    def check(self, token):
        self.client.force_authenticate(None)
        return self.client.get(f"/verify/{token}/")

    def test_the_check_shows_initials_school_and_term_and_nothing_else(self):
        self.download()
        document = IssuedDocument.objects.get()
        response = self.check(document.token)
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        for shown in ("This is a genuine report card", "BrightGate", "2026/2027", "First Term", "A. B."):
            self.assertIn(shown, page)
        for never in ("Amina", "Bello", "RC-1", "76", "Mathematics", str(document.id), str(self.school.id)):
            self.assertNotIn(never, page)
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        self.assertIn("no-cache", response["Cache-Control"])

    def test_the_issued_date_is_the_schools_own_day(self):
        self.download()
        document = IssuedDocument.objects.get()
        IssuedDocument.objects.filter(id=document.id).update(
            issued_at=datetime(2026, 12, 17, 23, 30, tzinfo=dt_timezone.utc)
        )
        self.assertIn("18 December 2026", self.check(document.token).content.decode())

    def test_a_replaced_copy_says_so(self):
        self.download()
        old = IssuedDocument.objects.get()
        self.cards["RC-1"] = dataclasses.replace(self.cards["RC-1"], version=2)
        self.download()
        self.assertIn("has been replaced", self.check(old.token).content.decode())

    def test_every_unknown_code_gets_the_same_answer(self):
        answers = {(r.status_code, r.content) for r in (self.check("x" * 32), self.check("short"), self.check("a$b" * 8))}
        self.assertEqual(len(answers), 1)
        self.assertEqual(next(iter(answers))[0], 404)

    @override_settings(DOCUMENT_CHECKS_PER_HOUR=2)
    def test_one_address_may_check_only_so_many_an_hour(self):
        from django.core.cache import cache

        cache.clear()
        self.assertEqual([self.check("y" * 32).status_code for _ in range(3)], [404, 404, 429])


def _png():
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (300, 100), (10, 10, 90)).save(buffer, format="PNG")
    return buffer.getvalue()
