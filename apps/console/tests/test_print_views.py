"""SkulGen Print in the console (SkulGen staff only) and the partner printer's portal at /printer/ (print.md 8, 9;
step 8). The portal never shows a printer a price, SkulGen's margin or a pupil's name, and no one but the printer's
own logins reaches a job or its files."""

from django.core import mail
from django.test import Client
from django.urls import reverse

from apps.printing import partners, production
from apps.printing.constants import State
from apps.printing.models import PrintFileDownload, PrintJob, PrintPartner, PrintSchoolSetting
from apps.printing.tests.test_production import PrinterSetup, png_bytes

PASSWORD = "a-long-test-password-1"


class ConsolePrintTests(PrinterSetup):
    def setUp(self):
        super().setUp()
        self.web = Client()
        self.web.force_login(self.staff_user)
        self.page = reverse("console:print_order", args=[self.order_json["id"]])

    def test_only_skulgen_staff_reach_the_print_pages(self):
        job = self.assign()
        file = production.job_files(job)[0]
        urls = [reverse("console:print_board"), self.page, reverse("console:printers"),
                reverse("console:print_file", args=[file.id]), reverse("console:print_photo", args=[job.id])]
        for user in (self.owner.user, self.printer):
            outsider = Client()
            outsider.force_login(user)
            for url in urls:
                response = outsider.get(url)
                self.assertEqual(response.status_code, 302, url)
                self.assertIn("/admin/login/", response.url)
        self.assertFalse(PrintFileDownload.objects.exists())

    def test_the_board_shows_what_needs_attention(self):
        response = self.web.get(reverse("console:print_board"))
        self.assertContains(response, self.model().reference)
        self.assertContains(response, "Confirmed")
        self.assertEqual(self.web.get(reverse("console:print_board"), {"state": "assigned"}).status_code, 200)

    def test_staff_switch_a_schools_printing_on_and_off(self):
        self.web.post(reverse("console:print_board"), {"school_id": self.school.id, "action": "switch_off"})
        self.assertFalse(PrintSchoolSetting.objects.get(school=self.school).enabled)
        self.web.post(reverse("console:print_board"), {"school_id": self.school.id, "action": "switch_on"})
        setting = PrintSchoolSetting.objects.get(school=self.school)
        self.assertTrue(setting.enabled)
        self.assertEqual(setting.changed_by, self.staff_user)

    def test_the_order_page_shows_the_cost_and_margin_to_staff(self):
        response = self.web.get(self.page)
        self.assertContains(response, "Printer's cost")
        self.assertContains(response, "SkulGen's margin")
        self.assertContains(response, "Zaria Press")

    def test_staff_give_the_order_to_a_printer_and_do_its_steps(self):
        mail.outbox.clear()
        due = (self.model().created_at.date().toordinal() + 7)
        from datetime import date

        with self.captureOnCommitCallbacks(execute=True):
            response = self.web.post(self.page, {"action": "assign", "partner_id": self.partner.id,
                                                 "due_on": date.fromordinal(due).isoformat(),
                                                 "packing_note": "By class"}, follow=True)
        self.assertContains(response, "Given to Zaria Press")
        self.assertEqual(self.model().state, State.ASSIGNED)
        self.assertEqual(len(mail.outbox), 1)
        job = PrintJob.objects.get()
        for step in ("accept", "start", "checked"):
            self.web.post(self.page, {"action": "on_behalf", "job_id": job.id, "step": step})
        self.assertEqual(self.model().state, State.QUALITY_CHECK)
        response = self.web.post(self.page, {"action": "on_behalf", "job_id": job.id, "step": "dispatched"},
                                 follow=True)
        self.assertContains(response, "not cleared this job")
        self.web.post(self.page, {"action": "waive", "which": "balance", "reason": "Pays at the end of term"})
        self.web.post(self.page, {"action": "on_behalf", "job_id": job.id, "step": "dispatched"})
        self.assertEqual(self.model().state, State.DISPATCHED)
        self.web.post(self.page, {"action": "mark_delivered", "note": "Phoned"})
        self.web.post(self.page, {"action": "close"})
        self.assertEqual(self.model().state, State.CLOSED)

    def test_a_refused_action_says_why_and_changes_nothing(self):
        response = self.web.post(self.page, {"action": "assign", "partner_id": self.partner.id, "due_on": "soon"},
                                 follow=True)
        self.assertContains(response, "Choose the day it must go out by")
        response = self.web.post(self.page, {"action": "hold", "reason": ""}, follow=True)
        self.assertContains(response, "Say why the order is on hold")
        self.assertEqual(self.model().state, State.CONFIRMED)

    def test_hold_release_and_cancel(self):
        self.web.post(self.page, {"action": "hold", "reason": "Checking with the school"})
        self.assertEqual(self.model().state, State.ON_HOLD)
        self.web.post(self.page, {"action": "release"})
        self.assertEqual(self.model().state, State.CONFIRMED)
        response = self.web.post(self.page, {"action": "cancel", "reason": "School asked"}, follow=True)
        self.assertContains(response, "Cancelled.")
        self.assertEqual(self.model().state, State.CANCELLED)

    def test_staff_answer_a_problem_the_school_reported(self):
        job = self.to_checked(self.assign())
        self.pay_balance()
        production.dispatched(self.printer, job.id, carrier="GIG")
        self.act(self.order_json, "report-problem", {"kind": "damaged", "description": "Rain got into one box"})
        page = self.web.get(self.page)
        self.assertContains(page, "Rain got into one box")
        self.assertContains(page, "Problem reported")
        board = self.web.get(reverse("console:print_board"))
        self.assertContains(board, "Problem reported")
        response = self.web.post(self.page, {"action": "resolve", "outcome": "reprint",
                                             "resolution": "Five cards reprinted and sent on Friday"}, follow=True)
        self.assertContains(response, "Answered.")
        self.assertEqual(self.model().state, State.CLOSED)
        self.assertEqual(self.detail(self.order_json)["problem"]["outcome"], "reprint")

    def test_staff_open_a_file_and_the_quality_photo(self):
        job = self.to_checked(self.assign())
        file = production.job_files(job)[0]
        response = self.web.get(reverse("console:print_file", args=[file.id]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertEqual(PrintFileDownload.objects.get().user, self.staff_user)
        photo = self.web.get(reverse("console:print_photo", args=[job.id]))
        self.assertEqual((photo.status_code, photo["Content-Type"]), (200, "image/png"))

    def test_staff_add_printers_and_their_logins(self):
        self.web.post(reverse("console:printers"), {"action": "create", "name": "Kano Prints", "area": "Kano",
                                                    "daily_capacity": "300"})
        kano = PrintPartner.objects.get(name="Kano Prints")
        response = self.web.post(reverse("console:printers"), {"action": "add_user", "partner_id": kano.id,
                                                               "email": "boss@kanoprints.ng"}, follow=True)
        self.assertContains(response, "Temporary password (shown only once)")
        again = self.web.get(reverse("console:printers"))
        self.assertNotContains(again, "Temporary password")
        response = self.web.post(reverse("console:printers"), {"action": "add_user", "partner_id": kano.id,
                                                               "email": self.owner.user.email}, follow=True)
        self.assertContains(response, "already signs in to a school")
        link = kano.users.get()
        self.web.post(reverse("console:printers"), {"action": "remove_user", "partner_id": kano.id,
                                                    "link_id": link.id})
        self.assertFalse(kano.users.get().is_active)
        self.web.post(reverse("console:printers"), {"action": "update", "partner_id": kano.id, "name": "Kano Prints"})
        kano.refresh_from_db()
        self.assertFalse(kano.is_active)


class PrinterPortalTests(PrinterSetup):
    def setUp(self):
        super().setUp()
        self.printer.set_password(PASSWORD)
        self.printer.save()
        self.web = Client()
        self.job = self.assign()

    def sign_in(self, email="ade@zariapress.ng", password=PASSWORD):
        return self.web.post(reverse("printer:login"), {"username": email, "password": password})

    def test_a_printer_signs_in_and_sees_the_job_without_prices_or_pupils(self):
        self.assertEqual(self.sign_in().status_code, 302)
        home = self.web.get(reverse("printer:home"))
        self.assertContains(home, self.model().reference)
        self.assertContains(home, "Offered to you")
        job_page = self.web.get(reverse("printer:job", args=[self.job.id]))
        self.assertContains(job_page, "Accept the job")
        order = self.model()
        amounts = [f"{minor / 100:,.2f}" for minor in (order.total_minor, order.cost_minor, order.deposit_minor)]
        for page in (home, job_page):
            html = page.content.decode().split("<body>", 1)[1]
            for hidden in ("Amina", "Musa", "Bello", "Danjuma", "₦", "NGN", "Printer's cost", "margin</", *amounts):
                self.assertNotIn(hidden, html)

    def test_wrong_passwords_lock_the_email(self):
        for _ in range(4):
            self.assertEqual(self.sign_in(password="wrong").status_code, 200)
        locked = self.sign_in(password="wrong")
        self.assertContains(locked, "paused for", status_code=429)
        self.assertEqual(self.sign_in().status_code, 429)

    def test_staff_and_school_logins_are_not_printers(self):
        self.web.force_login(self.staff_user)
        self.assertContains(self.web.get(reverse("printer:home")), "No printer here", status_code=403)
        self.web.force_login(self.owner.user)
        self.assertEqual(self.web.get(reverse("printer:job", args=[self.job.id])).status_code, 403)

    def test_a_new_login_must_choose_a_password_first(self):
        self.printer.must_change_password = True
        self.printer.save(update_fields=["must_change_password"])
        self.web.force_login(self.printer)
        response = self.web.get(reverse("printer:home"))
        self.assertRedirects(response, reverse("printer:password"), fetch_redirect_response=False)
        self.web.post(reverse("printer:password"), {"old_password": PASSWORD, "new_password1": "Another-long-pass-9",
                                                    "new_password2": "Another-long-pass-9"})
        self.printer.refresh_from_db()
        self.assertFalse(self.printer.must_change_password)
        self.assertEqual(self.web.get(reverse("printer:home")).status_code, 200)

    def test_another_printers_job_is_not_there(self):
        rival = partners.create_partner(self.staff_user, {"name": "Kano Prints"})
        other, _ = partners.add_user(self.staff_user, rival.id, email="boss@kanoprints.ng")
        other.user.must_change_password = False
        other.user.save(update_fields=["must_change_password"])
        self.web.force_login(other.user)
        self.assertEqual(self.web.get(reverse("printer:job", args=[self.job.id])).status_code, 404)
        self.web.post(reverse("printer:job", args=[self.job.id]), {"step": "accept"})
        self.assertEqual(PrintJob.objects.get(id=self.job.id).status, "offered")

    def test_the_printer_works_the_job_through_the_portal(self):
        self.web.force_login(self.printer)
        page = reverse("printer:job", args=[self.job.id])
        self.assertNotContains(self.web.get(page), "Files to print")
        self.web.post(page, {"step": "accept"})
        opened = self.web.get(page)
        self.assertContains(opened, "Files to print")
        link = opened.context["files"][0]["link"]
        download = self.web.get(link)
        self.assertEqual(download.status_code, 200)
        self.assertTrue(download.content.startswith(b"%PDF"))
        self.assertIn("attachment", download["Content-Disposition"])
        self.assertEqual(PrintFileDownload.objects.get().user, self.printer)

        self.web.post(page, {"step": "start"})
        from django.core.files.uploadedfile import SimpleUploadedFile

        photo = SimpleUploadedFile("check.png", png_bytes(), content_type="image/png")
        self.web.post(page, {"step": "checked", "photo": photo, "note": "All good"})
        self.assertEqual(self.model().state, State.QUALITY_CHECK)
        held = self.web.get(page)
        self.assertContains(held, "has not cleared this job to go out yet")
        self.assertNotContains(held, "balance")
        self.pay_balance()
        self.web.post(page, {"step": "dispatched", "carrier": "GIG", "tracking": "WB-9"})
        self.assertEqual(self.model().state, State.DISPATCHED)
        self.assertEqual(self.web.get(link).status_code, 410)

    def test_a_link_given_to_someone_else_opens_nothing(self):
        production.accept(self.printer, self.job.id)
        self.web.force_login(self.printer)
        link = self.web.get(reverse("printer:job", args=[self.job.id])).context["files"][0]["link"]
        colleague, _ = partners.add_user(self.staff_user, self.partner.id, email="night@zariapress.ng")
        colleague.user.must_change_password = False
        colleague.user.save(update_fields=["must_change_password"])
        other = Client()
        other.force_login(colleague.user)
        self.assertEqual(other.get(link).status_code, 404)
        self.assertFalse(PrintFileDownload.objects.exists())

    def test_signing_out(self):
        self.web.force_login(self.printer)
        self.assertEqual(self.web.get(reverse("printer:logout")).status_code, 405)
        self.web.post(reverse("printer:logout"))
        self.assertEqual(self.web.get(reverse("printer:home")).status_code, 302)
