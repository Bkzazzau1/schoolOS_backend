"""Proprietors registering themselves through a chapter's public form, and a
chapter bringing its existing members in from a spreadsheet."""

import io
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook

from apps.core.errors import Rejected
from apps.unions import joining
from apps.unions.models import UnionApplication, UnionMember

from .test_union_organising import UnionCase

APPLICANT = {"full_name": "Malam Sani Yusuf", "phone": "08055550001", "school_name": "Hope Academy",
             "email": "sani@hope.ng", "note": "Opened in 2019"}


def csv_file(text, name="members.csv"):
    return SimpleUploadedFile(name, text.encode("utf-8"), content_type="text/csv")


def xlsx_file(rows, name="members.xlsx"):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    return SimpleUploadedFile(name, out.getvalue())


class SelfRegistrationTests(UnionCase):
    def setUp(self):
        super().setUp()
        self.join = reverse("console:union_join", args=[self.state.id])

    def open(self, chapter=None):
        joining.set_open_to_applications(user=self.state_admin, association_id=(chapter or self.state).id, is_open=True)

    def test_the_form_is_shut_until_the_chapter_opens_it_and_shuts_again_when_closed(self):
        self.assertEqual(self.client.get(self.join).status_code, 404)
        self.assertEqual(self.client.post(self.join, APPLICANT).status_code, 404)
        self.assertEqual(UnionApplication.objects.count(), 0)

        self.client.force_login(self.state_admin)
        page = self.client.post(self.url("union_members", self.state), {"action": "open_joining"}, follow=True)
        self.assertContains(page, f"/console/union/join/{self.state.id}/")
        self.client.logout()
        self.assertContains(self.client.get(self.join), "Join NAPPS Kaduna State Chapter")

        self.client.force_login(self.state_admin)
        self.client.post(self.url("union_members", self.state), {"action": "close_joining"})
        self.client.logout()
        self.assertEqual(self.client.get(self.join).status_code, 404)

    def test_a_suspended_chapter_or_an_unknown_link_shows_the_form_as_not_open(self):
        self.open()
        self.state.status = "suspended"
        self.state.save(update_fields=["status"])
        self.assertEqual(self.client.get(self.join).status_code, 404)
        unknown = reverse("console:union_join", args=["00000000-0000-4000-8000-000000000000"])
        self.assertContains(self.client.get(unknown), "not open", status_code=404)

    def test_an_applicant_needs_no_sign_in_and_becomes_a_member_only_when_approved(self):
        self.open()
        page = self.client.post(self.join, APPLICANT, follow=True)
        self.assertContains(page, "your details were received")
        application = UnionApplication.objects.get()
        self.assertEqual((application.association, application.status), (self.state, "pending"))
        self.assertEqual(UnionMember.objects.count(), 0)

        self.client.force_login(self.state_admin)
        page = self.client.get(self.url("union_members", self.state))
        self.assertContains(page, "Waiting for approval (1)")
        self.assertContains(page, "Malam Sani Yusuf")
        page = self.client.post(self.url("union_members", self.state),
                                {"action": "approve", "application_id": application.id}, follow=True)
        self.assertContains(page, "Malam Sani Yusuf approved as member 1.")
        member = UnionMember.objects.get()
        self.assertEqual((member.phone, member.school_name, member.email), ("08055550001", "Hope Academy", "sani@hope.ng"))
        application.refresh_from_db()
        self.assertEqual((application.status, application.member, application.decided_by),
                         ("approved", member, self.state_admin))
        self.assertNotContains(self.client.get(self.url("union_members", self.state)), "Waiting for approval")

    def test_an_applicant_picks_a_chapter_under_the_link_and_that_chapter_gets_the_application(self):
        self.open()
        self.assertContains(self.client.get(self.join), "NAPPS Zaria Chapter")
        self.client.post(self.join, {**APPLICANT, "chapter_id": self.zaria.id})
        self.assertEqual(UnionApplication.objects.get().association, self.zaria)
        # The Zaria administrator decides it, on Zaria's own page.
        self.client.force_login(self.zaria_admin)
        self.assertContains(self.client.get(self.url("union_members", self.zaria)), "Malam Sani Yusuf")

    def test_a_chapter_outside_the_link_is_refused(self):
        self.open()
        page = self.client.post(self.join, {**APPLICANT, "chapter_id": self.elsewhere.id})
        self.assertContains(page, "Choose your chapter from the list.", status_code=400)
        # What they typed is still in the form.
        self.assertContains(page, "Malam Sani Yusuf", status_code=400)
        self.assertEqual(UnionApplication.objects.count(), 0)

    def test_name_phone_and_school_are_all_required(self):
        self.open()
        for missing, said in (("full_name", "name"), ("phone", "phone number"), ("school_name", "school")):
            page = self.client.post(self.join, {**APPLICANT, missing: ""})
            self.assertContains(page, said, status_code=400)
        self.assertEqual(UnionApplication.objects.count(), 0)

    def test_applying_twice_or_as_an_existing_member_keeps_one_line_and_tells_the_stranger_nothing(self):
        self.open()
        self.member(chapter=self.state, phone="08031234567")
        for payload in (APPLICANT, APPLICANT, {**APPLICANT, "full_name": "Somebody Curious", "phone": "08031234567", "email": ""}):
            page = self.client.post(self.join, payload, follow=True)
            self.assertContains(page, "your details were received")
        self.assertEqual(UnionApplication.objects.count(), 1)

    def test_a_script_filling_the_hidden_field_is_thanked_and_nothing_is_kept(self):
        self.open()
        page = self.client.post(self.join, {**APPLICANT, "website": "http://spam.example"}, follow=True)
        self.assertContains(page, "your details were received")
        self.assertEqual(UnionApplication.objects.count(), 0)

    def test_a_chapter_stops_taking_applications_once_too_many_are_waiting(self):
        self.open()
        UnionApplication.objects.bulk_create([
            UnionApplication(association=self.state, full_name=f"Person {n}", phone=f"0700000{n:04d}", school_name="A School")
            for n in range(joining.MAX_WAITING)
        ])
        page = self.client.post(self.join, APPLICANT)
        self.assertContains(page, "many applications waiting", status_code=400)
        self.assertEqual(UnionApplication.objects.count(), joining.MAX_WAITING)

    def test_declining_takes_it_off_the_list_and_it_cannot_be_decided_twice(self):
        self.open()
        self.client.post(self.join, APPLICANT)
        application = UnionApplication.objects.get()
        self.client.force_login(self.state_admin)
        page = self.client.post(self.url("union_members", self.state),
                                {"action": "decline", "application_id": application.id}, follow=True)
        self.assertContains(page, "application was declined")
        self.assertEqual(UnionMember.objects.count(), 0)
        page = self.client.post(self.url("union_members", self.state),
                                {"action": "approve", "application_id": application.id}, follow=True)
        self.assertContains(page, "already been decided")
        self.assertEqual(UnionMember.objects.count(), 0)

    def test_approving_someone_who_is_on_the_register_by_now_is_refused_and_stays_waiting(self):
        self.open()
        self.client.post(self.join, APPLICANT)
        self.member(chapter=self.state, full_name="Sani Yusuf", phone="08055550001", email="")
        with self.assertRaises(Rejected) as refused:
            joining.approve_application(user=self.state_admin, association_id=self.state.id,
                                        application_id=UnionApplication.objects.get().id)
        self.assertIn("already registered", refused.exception.message)
        self.assertEqual(UnionApplication.objects.get().status, "pending")

    def test_only_the_chapters_own_administrators_decide_its_applications(self):
        self.open()
        self.client.post(self.join, APPLICANT)
        application = UnionApplication.objects.get()
        # Zaria's administrator runs a chapter under the state, not the state itself.
        with self.assertRaises(Rejected):
            joining.approve_application(user=self.zaria_admin, association_id=self.state.id, application_id=application.id)
        with self.assertRaises(Rejected):
            joining.set_open_to_applications(user=self.zaria_admin, association_id=self.state.id, is_open=False)
        # And an application cannot be approved onto a different chapter's register.
        with self.assertRaises(Rejected):
            joining.approve_application(user=self.state_admin, association_id=self.zaria.id, application_id=application.id)
        self.assertEqual(UnionMember.objects.count(), 0)


class SpreadsheetImportTests(UnionCase):
    def bring_in(self, upload, chapter=None, by=None):
        return joining.import_members(user=by or self.state_admin, association_id=(chapter or self.zaria).id, upload=upload)

    def test_a_csv_file_adds_every_good_row_and_numbers_them_in_order(self):
        report = self.bring_in(csv_file(
            "Name,Phone,Email,School,Position,Joined\n"
            "Hajiya Amina Bello,08031234567,amina@school.ng,Bright Stars Academy,Chairman,2021-03-04\n"
            "\n"
            "Mr John Okafor,08039990000,,Royal Kids School,,15/01/2020\n"
        ))
        self.assertEqual((report["added"], report["skipped_count"]), (2, 0))
        first, second = UnionMember.objects.filter(association=self.zaria)
        self.assertEqual((first.number, first.full_name, first.position, first.joined_on),
                         (1, "Hajiya Amina Bello", "Chairman", date(2021, 3, 4)))
        self.assertEqual((second.number, second.school_name, second.joined_on), (2, "Royal Kids School", date(2020, 1, 15)))

    def test_an_excel_file_is_read_with_its_own_headings_in_any_order_and_phones_keep_their_zero(self):
        report = self.bring_in(xlsx_file([
            ["S/N", "Name of School", "PROPRIETOR'S NAME", "GSM No.", "Date Joined"],
            [1, "Bright Stars Academy", "Hajiya Amina Bello", 8031234567, date(2022, 5, 6)],
            [2, "Royal Kids School", "Mr John Okafor", "0803 999 0000", None],
        ]))
        self.assertEqual((report["added"], report["skipped_count"]), (2, 0))
        self.assertEqual(report["missing_columns"], ["Email", "Position"])
        first, second = UnionMember.objects.filter(association=self.zaria)
        self.assertEqual((first.full_name, first.phone, first.school_name, first.joined_on),
                         ("Hajiya Amina Bello", "08031234567", "Bright Stars Academy", date(2022, 5, 6)))
        self.assertEqual(second.phone, "0803 999 0000")

    def test_bad_rows_are_listed_with_their_row_number_and_the_rest_still_go_in(self):
        self.member(phone="08031234567", email="")
        report = self.bring_in(csv_file(
            "Name,Phone,Email,Joined\n"
            "Already Here,08031234567,,\n"          # row 2: on the register
            ",08030000001,,\n"                       # row 3: no name
            "Bad Email,08030000002,not-an-email,\n"  # row 4
            "Bad Date,08030000003,,sometime\n"       # row 5
            "Twice In File,08030000004,,\n"          # row 6: fine
            "Twice Again,08030000004,,\n"            # row 7: same phone as row 6
            "Good One,08030000005,good@one.ng,\n"    # row 8: fine
        ))
        self.assertEqual((report["added"], report["skipped_count"]), (2, 5))
        self.assertEqual([line["row"] for line in report["skipped"]], [2, 3, 4, 5, 7])
        reasons = " | ".join(line["why"] for line in report["skipped"])
        for said in ("already registered", "member's name", "email address is not valid", "is not a date"):
            self.assertIn(said, reasons)
        self.assertEqual(UnionMember.objects.filter(association=self.zaria).count(), 3)

    def test_uploading_the_same_file_twice_adds_nobody_the_second_time(self):
        text = "Name,Phone\nHajiya Amina Bello,08031234567\nMr John Okafor,08039990000\n"
        self.assertEqual(self.bring_in(csv_file(text))["added"], 2)
        again = self.bring_in(csv_file(text))
        self.assertEqual((again["added"], again["skipped_count"]), (0, 2))

    def test_a_semicolon_csv_from_excel_with_a_byte_order_mark_is_read(self):
        upload = SimpleUploadedFile("m.csv", "﻿Name;Phone\nHajiya Amina Bello;08031234567\n".encode("utf-8"))
        self.assertEqual(self.bring_in(upload)["added"], 1)

    def test_files_that_cannot_be_used_are_refused_whole_with_the_reason(self):
        for upload, said in (
            (csv_file("Phone,School\n0803,X\n"), "must be the column headings"),
            (csv_file(""), "empty"),
            (SimpleUploadedFile("members.xls", b"old"), "Save As"),
            (SimpleUploadedFile("members.pdf", b"%PDF"), "Excel file (.xlsx) or a CSV"),
            (SimpleUploadedFile("members.xlsx", b"this is not a workbook"), "could not be opened"),
            (csv_file("Name\n" + "A Person\n" * (joining.MAX_ROWS + 1)), "more than"),
            (SimpleUploadedFile("big.csv", b"Name\n" + b"x" * (joining.MAX_UPLOAD_BYTES + 1)), "larger than 2 MB"),
        ):
            with self.assertRaises(Rejected) as refused:
                self.bring_in(upload)
            self.assertIn(said, refused.exception.message)
        self.assertEqual(UnionMember.objects.count(), 0)

    def test_only_someone_who_runs_the_chapter_can_import_into_it(self):
        with self.assertRaises(Rejected):
            self.bring_in(csv_file("Name\nA Person\n"), chapter=self.state, by=self.zaria_admin)
        self.assertEqual(UnionMember.objects.count(), 0)

    def test_the_members_page_takes_the_upload_and_lists_what_was_skipped_once(self):
        self.client.force_login(self.zaria_admin)
        url = self.url("union_members", self.zaria)
        page = self.client.post(url, {"action": "import", "file": csv_file(
            "Name,Phone\nHajiya Amina Bello,08031234567\n,08030000001\n")}, follow=True)
        self.assertContains(page, "1 member(s) added from the file.")
        self.assertContains(page, "Rows that were not added (1)")
        self.assertContains(page, "Hajiya Amina Bello")
        self.assertNotContains(self.client.get(url), "Rows that were not added")

        page = self.client.post(url, {"action": "import"}, follow=True)
        self.assertContains(page, "Choose the spreadsheet file first.")

    def test_the_template_downloads_as_a_csv_that_imports_cleanly(self):
        self.client.force_login(self.zaria_admin)
        response = self.client.get(self.url("union_members", self.zaria) + "?template=csv")
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertEqual(self.bring_in(csv_file(response.content.decode()))["added"], 1)
