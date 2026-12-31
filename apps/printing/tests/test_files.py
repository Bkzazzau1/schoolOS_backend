"""The files the printer prints (apps/printing/files.py, jobs.py): the frozen copies, one class to a file in roster
order, made in the background, retried, and never changed after approval."""

from datetime import timedelta
from unittest import mock

from django.test import SimpleTestCase
from django.utils import timezone

from apps.designs.models import IssuedDocument
from apps.printing import files, jobs
from apps.printing.constants import MAX_ATTEMPTS, JobStatus
from apps.printing.models import PrintFile, PrintFileJob, PrintOrder
from apps.report_cards.services import reopen_report_card

from .base import PrintTestCase, one_page_pdf, page_widths


class PartsTests(SimpleTestCase):
    def test_as_many_cards_in_a_part_as_stay_under_the_limit(self):
        self.assertEqual(files.parts([b"x" * 4] * 5, limit=10), [[0, 1], [2, 3], [4]])
        self.assertEqual(files.parts([b"x" * 30, b"x"], limit=10), [[0], [1]])
        self.assertEqual(files.parts([]), [])

    def test_joining_keeps_every_page_in_order(self):
        data, pages = files.join([one_page_pdf(301), one_page_pdf(302), one_page_pdf(303)], "PR-00001 Primary 5A")
        self.assertEqual((pages, page_widths(data)), (3, [301, 302, 303]))


class FilesTests(PrintTestCase):
    def setUp(self):
        super().setUp()
        self.amina = self.pupil(self.primary, "Amina", "Bello")
        self.musa = self.pupil(self.primary, "Musa", "Danjuma")
        self.kabir = self.pupil(self.jss, "Kabir", "Abubakar")
        self.zainab = self.pupil(self.primary, "Zainab", "Umar")

    def widths_of(self, *students):
        return [self.widths[s.full_name] for s in students]

    def test_one_file_a_class_with_the_frozen_copies_in_roster_order_and_nobody_left_out(self):
        order = self.order(classes=[self.primary, self.jss])
        zainab = next(p["studentId"] for p in order["check"]["pupils"] if p["name"] == "Zainab Umar")
        self.act(order, "leave-out", {"studentId": zainab, "reason": "Left the school"})
        ready = self.made(order)
        made = ready["files"]["items"]
        self.assertEqual([(f["className"], f["copies"], f["pages"]) for f in made], [("Primary 5A", 2, 2), ("JSS 1A", 1, 1)])
        self.assertEqual(page_widths(self.file_bytes(order, made[0])), self.widths_of(self.amina, self.musa))
        self.assertEqual(page_widths(self.file_bytes(order, made[1])), self.widths_of(self.kabir))
        # They are the copies the QR codes check, one for each pupil printed.
        copies = IssuedDocument.objects.filter(school=self.school, status="valid")
        self.assertEqual(copies.count(), 3)
        printed = PrintOrder.objects.get(id=order["id"]).items.filter(left_out=False)
        self.assertEqual({i.issued_document_id for i in printed}, {str(c.id) for c in copies})

    def test_a_class_too_large_for_one_file_is_split_into_parts(self):
        order = self.order()
        with mock.patch("apps.printing.files.FILE_PART_MAX_BYTES", 1):
            made = self.made(order)["files"]["items"]
        self.assertEqual([(f["part"], f["parts"], f["copies"]) for f in made], [(1, 3, 1), (2, 3, 1), (3, 3, 1)])

    def test_nobody_else_can_open_the_files(self):
        order = self.order()
        made = self.made(order)["files"]["items"]
        path = f"orders/{order['id']}/files/{made[0]['id']}/"
        self.assertEqual(self.get(path, who=self.members["teacher"]).status_code, 403)
        self.assertEqual(self.get(path, who=self.other_owner).status_code, 403)
        self.assertEqual(self.get(f"orders/{order['id']}/files/{order['id']}/").status_code, 404)

    def test_a_card_reopened_while_the_files_are_made_sends_the_order_back_to_draft(self):
        order = self.order()
        self.act(order, "submit")
        reopen_report_card(actor=self.admin, external_id=self.card_of(self.musa).external_id, reason="Wrong score")
        jobs.drain()
        back = self.detail(order)
        self.assertEqual((back["state"], back["files"]["status"]), ("draft", "none"))
        self.assertIn("Musa Danjuma", back["files"]["error"])
        self.assertEqual(back["events"][-1]["action"], "returned")
        self.assertEqual(back["events"][-1]["by"], "SkulGen")
        checked = self.act(order, "check")
        problems = {p["name"]: [x["code"] for x in p["problems"]] for p in checked["check"]["pupils"]}
        self.assertEqual(problems["Musa Danjuma"], ["no_released_card"])

    def test_a_card_reopened_after_the_files_were_made_stops_the_approval(self):
        order = self.order()
        ready = self.made(order)
        reopen_report_card(actor=self.admin, external_id=self.card_of(self.amina).external_id, reason="Wrong score")
        refused = self.post(f"orders/{order['id']}/approve/", {"expectedTotalMinor": ready["price"]["totalMinor"]})
        self.assertEqual((refused.status_code, refused.json()["code"]), (422, "files_out_of_date"))
        self.assertIn("Amina Bello", refused.json()["message"])

    def test_after_approval_a_correction_does_not_change_the_frozen_file_and_the_school_is_told(self):
        order = self.order()
        approved = self.approved(order)
        before = self.file_bytes(order, approved["files"]["items"][0])
        reopen_report_card(actor=self.admin, external_id=self.card_of(self.amina).external_id, reason="Wrong score")
        after = self.detail(order)
        self.assertEqual(self.file_bytes(order, after["files"]["items"][0]), before)
        replaced = {p["name"]: p["copyReplaced"] for p in after["check"]["pupils"]}
        self.assertEqual(replaced, {"Amina Bello": True, "Musa Danjuma": False, "Zainab Umar": False})

    def test_work_that_fails_is_tried_again_then_given_up_and_the_order_goes_back_to_draft(self):
        order = self.order()
        self.act(order, "submit")
        with mock.patch("apps.designs.pdf.available", return_value=False):
            job = jobs.run_next()
            self.assertEqual((job.status, job.last_error_code, job.attempts), (JobStatus.RETRY, "pdf_unavailable", 1))
            self.assertIsNone(jobs.run_next())  # it waits before trying again
            for _ in range(MAX_ATTEMPTS - 1):
                PrintFileJob.objects.filter(id=job.id).update(run_after=timezone.now() - timedelta(seconds=1))
                job = jobs.run_next()
        self.assertEqual((job.status, job.attempts), (JobStatus.FAILED, MAX_ATTEMPTS))
        back = self.detail(order)
        self.assertEqual((back["state"], back["files"]["status"]), ("draft", "failed"))
        self.assertEqual(back["events"][-1]["action"], "files_failed")
        # Sending it again starts fresh.
        self.assertEqual(self.made(order)["files"]["status"], "ready")

    def test_a_retry_does_not_make_a_class_already_made_again(self):
        self.pupil(self.jss, "Sadiq", "Lawal")
        order = self.order(classes=[self.primary, self.jss])
        self.act(order, "submit")
        real_issue = files.sources.issue
        calls = []

        def fail_in_jss(membership, card_id):
            calls.append(card_id)
            if card_id == self.card_of(self.kabir).external_id and calls.count(card_id) == 1:
                raise RuntimeError("storage hiccup")
            return real_issue(membership, card_id)

        with mock.patch("apps.printing.files.sources.issue", side_effect=fail_in_jss):
            self.assertEqual(jobs.run_next().status, JobStatus.RETRY)
            self.assertEqual(PrintFile.objects.filter(order_id=order["id"]).count(), 1)
            PrintFileJob.objects.update(run_after=timezone.now() - timedelta(seconds=1))
            self.assertEqual(jobs.run_next().status, JobStatus.SUCCEEDED)
        self.assertEqual(PrintFile.objects.filter(order_id=order["id"]).count(), 2)
        primary_cards = {self.card_of(s).external_id for s in (self.amina, self.musa, self.zainab)}
        self.assertEqual(sum(1 for c in calls if c in primary_cards), 3)

    def test_a_job_for_an_earlier_round_does_nothing(self):
        order = self.order()
        self.act(order, "submit")
        self.act(order, "return", {})
        self.act(order, "submit")
        jobs.drain()
        stored = PrintOrder.objects.get(id=order["id"])
        self.assertEqual((stored.files_round, stored.files_status), (2, "ready"))
        self.assertEqual(set(PrintFile.objects.filter(order=stored).values_list("round", flat=True)), {2})
