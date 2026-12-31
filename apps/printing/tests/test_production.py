"""An order with its partner printer (docs/features/print.md 6, 9; step 8): SkulGen gives it to a printer, the
printer accepts or declines, prints, checks it with a photo and sends it out once it is paid for. Files open only
to that printer's logins, through short links, while the job is being worked on, and every opening is recorded."""

import io
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail, signing
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied

from apps.core.errors import Rejected
from apps.notifications.models import Notification
from apps.printing import partners, payments, production
from apps.printing.constants import State
from apps.printing.models import PrintFileDownload, PrintJob, PrintOrder, PrintPriceBand

from .base import PrintTestCase

User = get_user_model()
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def png_bytes() -> bytes:
    try:
        from PIL import Image
    except ImportError:
        return PNG
    out = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(out, format="PNG")
    return out.getvalue()


class PrinterSetup(PrintTestCase):
    """A confirmed order, a SkulGen staff login and a partner printer with one login."""

    def setUp(self):
        super().setUp()
        self.pupil(self.primary, "Amina", "Bello")
        self.pupil(self.primary, "Musa", "Danjuma")
        PrintPriceBand.objects.update(placeholder=False)
        self.staff_user = User.objects.create_user("ops@skulgen.com", "x-unused-x", is_staff=True)
        self.partner = partners.create_partner(self.staff_user, {
            "name": "Zaria Press", "phone": "08000000000", "email": "jobs@zariapress.ng", "area": "Zaria",
            "daily_capacity": "500"})
        link, self.temporary = partners.add_user(self.staff_user, self.partner.id, email="Ade@ZariaPress.ng",
                                                 full_name="Ade Musa")
        self.printer = link.user
        self.printer.must_change_password = False
        self.printer.save(update_fields=["must_change_password"])
        self.order_json = self.approved(self.order())
        payments.waive(self.staff_user, self.order_json["id"], "deposit", "Known school, pays on delivery")
        self.assertEqual(self.model().state, State.CONFIRMED)

    def model(self) -> PrintOrder:
        return PrintOrder.objects.get(id=self.order_json["id"])

    def assign(self, days=5, partner=None):
        with self.captureOnCommitCallbacks(execute=True):
            return production.assign(self.staff_user, self.order_json["id"], (partner or self.partner).id,
                                     timezone.localdate() + timedelta(days=days), "Box by class, label each box")

    def to_checked(self, job):
        production.accept(self.printer, job.id)
        production.start(self.printer, job.id)
        return production.quality_checked(self.printer, job.id, photo=png_bytes(), photo_type="image/png",
                                          note="Colours good")

    def pay_balance(self):
        order = self.model()
        PrintOrder.objects.filter(id=order.id).update(paid_minor=order.total_minor)


class AssigningTests(PrinterSetup):
    def test_a_confirmed_order_goes_to_a_printer_who_is_emailed_without_pupils_or_prices(self):
        mail.outbox.clear()
        job = self.assign()
        order = self.model()
        self.assertEqual((order.state, job.status, job.partner_id), (State.ASSIGNED, "offered", self.partner.id))
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(set(sent.to), {"ade@zariapress.ng", "jobs@zariapress.ng"})
        self.assertIn(order.reference, sent.body)
        for secret in ("Amina", "Musa", "Bello", "₦", "NGN", self.school.name):
            self.assertNotIn(secret, sent.body)
        self.assertEqual(order.events.last().action, "assigned")

    def test_only_a_confirmed_order_with_no_printer_is_assigned(self):
        self.assign()
        with self.assertRaisesMessage(Rejected, "Only a confirmed order"):
            self.assign()
        PrintOrder.objects.filter(id=self.order_json["id"]).update(state=State.AWAITING_PAYMENT)
        PrintJob.objects.all().delete()
        with self.assertRaisesMessage(Rejected, "Only a confirmed order"):
            self.assign()

    def test_the_due_day_and_an_active_printer_are_needed(self):
        with self.assertRaisesMessage(Rejected, "cannot be in the past"):
            production.assign(self.staff_user, self.order_json["id"], self.partner.id,
                              timezone.localdate() - timedelta(days=1))
        self.partner.is_active = False
        self.partner.save(update_fields=["is_active"])
        with self.assertRaisesMessage(Rejected, "active printer"):
            self.assign()

    def test_only_skulgen_staff_assign(self):
        for who in (self.printer, self.owner.user):
            with self.assertRaises(PermissionDenied):
                production.assign(who, self.order_json["id"], self.partner.id, timezone.localdate())

    def test_a_declined_job_goes_back_for_another_printer(self):
        job = self.assign()
        production.decline(self.printer, job.id, "Machine down until Friday")
        self.assertEqual(self.model().state, State.CONFIRMED)
        self.assertEqual(PrintJob.objects.get(id=job.id).status, "declined")
        with self.assertRaisesMessage(Rejected, "Say why"):
            production.decline(self.printer, self.assign(partner=self.partner).id, "  ")
        second = production.open_job(self.model())
        self.assertNotEqual(second.id, job.id)

    def test_skulgen_takes_a_job_back_before_printing_starts_only(self):
        job = self.assign()
        production.withdraw(self.staff_user, job.id, "Moving it to a nearer printer")
        self.assertEqual((self.model().state, PrintJob.objects.get(id=job.id).status), (State.CONFIRMED, "withdrawn"))
        job = self.assign()
        production.accept(self.printer, job.id)
        production.start(self.printer, job.id)
        with self.assertRaisesMessage(Rejected, "Put the order on hold instead"):
            production.withdraw(self.staff_user, job.id, "Too late")


class PrintingTests(PrinterSetup):
    def test_the_whole_way_to_the_school_once_the_balance_is_paid(self):
        job = self.assign()
        production.accept(self.printer, job.id)
        production.start(self.printer, job.id)
        self.assertEqual(self.model().state, State.IN_PRODUCTION)
        production.quality_checked(self.printer, job.id, photo=png_bytes(), photo_type="image/png", note="Good")
        job.refresh_from_db()
        self.assertIsNotNone(job.quality_photo_id)
        self.assertEqual(job.quality_photo.category, "print_quality_photo")
        self.assertEqual(self.model().state, State.QUALITY_CHECK)

        self.assertFalse(production.may_go_out(self.model()))
        with self.assertRaisesMessage(Rejected, "SkulGen has not cleared this job"):
            production.dispatched(self.printer, job.id, carrier="GIG")
        self.assertIn("balance_holds_it", production.flags(self.model(), job))

        self.pay_balance()
        self.assertTrue(production.may_go_out(self.model()))
        Notification.objects.all().delete()
        with self.captureOnCommitCallbacks(execute=True):
            production.dispatched(self.printer, job.id, carrier="GIG Logistics", tracking="WB-123")
        order = self.model()
        self.assertEqual(order.state, State.DISPATCHED)
        told = Notification.objects.filter(kind="print_order_dispatched")
        self.assertIn(self.owner.id, set(told.values_list("recipient_id", flat=True)))
        self.assertNotIn("Amina", told.first().message)
        by_printer = order.events.filter(printer_user=self.printer).values_list("action", flat=True)
        self.assertEqual(list(by_printer), ["printer_accepted", "printing_started", "quality_checked", "dispatched"])

    def test_a_balance_let_go_also_clears_it_to_go_out(self):
        job = self.to_checked(self.assign())
        payments.waive(self.staff_user, self.order_json["id"], "balance", "Pays at the end of term")
        self.assertTrue(production.may_go_out(self.model()))
        production.dispatched(self.printer, job.id)
        self.assertEqual(self.model().state, State.DISPATCHED)

    def test_the_steps_go_in_order(self):
        job = self.assign()
        with self.assertRaisesMessage(Rejected, "Accept the job"):
            production.start(self.printer, job.id)
        production.accept(self.printer, job.id)
        with self.assertRaisesMessage(Rejected, "Only a job waiting"):
            production.accept(self.printer, job.id)
        with self.assertRaisesMessage(Rejected, "Start printing"):
            production.quality_checked(self.printer, job.id, photo=png_bytes(), photo_type="image/png")
        production.start(self.printer, job.id)
        with self.assertRaisesMessage(Rejected, "Do the quality check"):
            production.dispatched(self.printer, job.id)

    def test_the_printer_must_send_a_real_photo(self):
        job = self.assign()
        production.accept(self.printer, job.id)
        production.start(self.printer, job.id)
        with self.assertRaisesMessage(Rejected, "Add a photo"):
            production.quality_checked(self.printer, job.id, photo=None)
        with self.assertRaisesMessage(Rejected, "JPEG or PNG"):
            production.quality_checked(self.printer, job.id, photo=b"%PDF-1.7", photo_type="application/pdf")
        with self.assertRaises(Rejected):
            production.quality_checked(self.printer, job.id, photo=b"not a png at all" * 4, photo_type="image/png")
        with mock.patch("apps.printing.production.PHOTO_MAX_BYTES", 10):
            with self.assertRaisesMessage(Rejected, "too big"):
                production.quality_checked(self.printer, job.id, photo=png_bytes(), photo_type="image/png")
        self.assertEqual(self.model().state, State.IN_PRODUCTION)

    def test_skulgen_may_do_a_step_for_the_printer_and_it_is_recorded_as_skulgen(self):
        job = self.assign()
        production.accept(self.staff_user, job.id, staff=True)
        production.start(self.staff_user, job.id, staff=True)
        production.quality_checked(self.staff_user, job.id, photo=None, note="Phoned in", staff=True)
        event = self.model().events.last()
        self.assertEqual((event.action, event.staff_user_id, event.printer_user_id, event.actor_id),
                         ("quality_checked", self.staff_user.id, None, None))
        with self.assertRaises(PermissionDenied):
            production.accept(self.printer, job.id, staff=True)

    def test_another_printer_cannot_reach_the_job(self):
        job = self.assign()
        rival = partners.create_partner(self.staff_user, {"name": "Kano Prints"})
        other, _ = partners.add_user(self.staff_user, rival.id, email="boss@kanoprints.ng")
        for who in (other.user, self.owner.user, self.staff_user):
            with self.assertRaises(NotFound):
                production.accept(who, job.id)
        self.assertEqual(PrintJob.objects.get(id=job.id).status, "offered")

    def test_a_held_or_cancelled_order_stops_the_printer(self):
        from apps.printing import delivery

        job = self.assign()
        production.accept(self.printer, job.id)
        delivery.hold(self.staff_user, self.order_json["id"], "School asked us to wait")
        with self.assertRaisesMessage(Rejected, "paused"):
            production.start(self.printer, job.id)
        delivery.release(self.staff_user, self.order_json["id"])
        self.assertEqual(self.model().state, State.ASSIGNED)
        production.start(self.printer, job.id)
        delivery.staff_cancel(self.staff_user, self.order_json["id"], "School closed early")
        self.assertEqual(PrintJob.objects.get(id=job.id).status, "withdrawn")
        with self.assertRaisesMessage(Rejected, "cancelled"):
            production.quality_checked(self.printer, job.id, photo=png_bytes(), photo_type="image/png")

    def test_the_board_flags_late_and_unanswered_jobs(self):
        job = self.assign(days=1)
        self.assertIn("at_risk", production.flags(self.model(), job))
        PrintJob.objects.filter(id=job.id).update(due_on=timezone.localdate() - timedelta(days=1),
                                                  assigned_at=timezone.now() - timedelta(days=2))
        job.refresh_from_db()
        found = production.flags(self.model(), job)
        self.assertIn("late", found)
        self.assertIn("unanswered", found)
        self.assertEqual(production.work_in_hand(self.partner), self.model().quantity)


class FileTests(PrinterSetup):
    def setUp(self):
        super().setUp()
        self.job = self.assign()

    def link(self, file=None, user=None):
        files = production.job_files(self.job)
        self.assertTrue(files)
        return production.file_link(user or self.printer, self.job, file or files[0])

    def test_files_are_closed_until_the_printer_accepts(self):
        self.assertFalse(production.files_open(self.job))
        token = self.link()
        with self.assertRaisesMessage(Rejected, "closed"):
            production.open_file(self.printer, token)

    def test_an_accepted_job_opens_its_files_and_each_opening_is_recorded(self):
        production.accept(self.printer, self.job.id)
        self.job.refresh_from_db()
        file, data = production.open_file(self.printer, self.link(), ip="10.0.0.9")
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertEqual(file.order_id, self.job.order_id)
        download = PrintFileDownload.objects.get()
        self.assertEqual((download.user_id, download.job_id, download.ip), (self.printer.id, self.job.id, "10.0.0.9"))

    def test_a_link_works_only_for_its_login_and_for_ten_minutes(self):
        production.accept(self.printer, self.job.id)
        self.job.refresh_from_db()
        token = self.link()
        colleague, _ = partners.add_user(self.staff_user, self.partner.id, email="night@zariapress.ng")
        with self.assertRaises(NotFound):
            production.open_file(colleague.user, token)
        with self.assertRaises(NotFound):
            production.open_file(self.printer, token[:-2] + "xx")
        self.assertEqual(production.FILE_LINK_SECONDS, 600)
        with mock.patch("apps.printing.production.FILE_LINK_SECONDS", -1):
            with self.assertRaisesMessage(Rejected, "expired"):
                production.open_file(self.printer, token)
        self.assertFalse(PrintFileDownload.objects.exists())

    def test_a_link_for_another_printers_job_or_an_old_round_opens_nothing(self):
        production.accept(self.printer, self.job.id)
        self.job.refresh_from_db()
        file = production.job_files(self.job)[0]
        forged = signing.dumps({"j": str(self.job.id), "f": str(file.id), "u": str(self.printer.pk)},
                               salt="printing.file-link", compress=True)
        PrintOrder.objects.filter(id=self.job.order_id).update(files_round=file.round + 1)
        with self.assertRaises(NotFound):
            production.open_file(self.printer, forged)
        rival = partners.create_partner(self.staff_user, {"name": "Kano Prints"})
        other, _ = partners.add_user(self.staff_user, rival.id, email="boss@kanoprints.ng")
        theirs = signing.dumps({"j": str(self.job.id), "f": str(file.id), "u": str(other.user.pk)},
                               salt="printing.file-link", compress=True)
        with self.assertRaises(NotFound):
            production.open_file(other.user, theirs)

    def test_hold_and_dispatch_close_the_files(self):
        production.accept(self.printer, self.job.id)
        self.job.refresh_from_db()
        token = self.link()
        from apps.printing import delivery

        delivery.hold(self.staff_user, self.order_json["id"], "Checking the school's order")
        with self.assertRaisesMessage(Rejected, "closed"):
            production.open_file(self.printer, token)
        delivery.release(self.staff_user, self.order_json["id"])
        production.open_file(self.printer, token)
        production.start(self.printer, self.job.id)
        production.quality_checked(self.printer, self.job.id, photo=png_bytes(), photo_type="image/png")
        self.pay_balance()
        production.dispatched(self.printer, self.job.id)
        with self.assertRaisesMessage(Rejected, "closed"):
            production.open_file(self.printer, token)

    def test_a_removed_login_loses_the_files(self):
        production.accept(self.printer, self.job.id)
        self.job.refresh_from_db()
        token = self.link()
        partners.remove_user(self.staff_user, self.partner.id, self.printer.print_partner_links.get().id)
        with self.assertRaises(NotFound):
            production.open_file(self.printer, token)

    def test_staff_open_a_file_and_it_is_recorded(self):
        file = production.job_files(self.job)[0]
        production.staff_open_file(self.staff_user, file.id)
        self.assertEqual(PrintFileDownload.objects.get().job_id, None)
        with self.assertRaises(PermissionDenied):
            production.staff_open_file(self.printer, file.id)


class PartnerLoginTests(PrinterSetup):
    def test_a_new_login_gets_a_one_time_password(self):
        self.assertTrue(self.temporary)
        self.assertTrue(self.printer.check_password(self.temporary))
        self.assertFalse(self.printer.is_staff)
        self.assertEqual(partners.partners_for(self.printer), [self.partner])

    def test_staff_school_and_switched_off_logins_are_never_printers(self):
        with self.assertRaisesMessage(Rejected, "SkulGen staff login"):
            partners.add_user(self.staff_user, self.partner.id, email="ops@skulgen.com")
        with self.assertRaisesMessage(Rejected, "signs in to a school"):
            partners.add_user(self.staff_user, self.partner.id, email=self.owner.user.email)
        with self.assertRaisesMessage(Rejected, "already signs in for this printer"):
            partners.add_user(self.staff_user, self.partner.id, email="ade@zariapress.ng")
        self.assertEqual(partners.partners_for(self.staff_user), [])
        self.assertEqual(partners.partners_for(self.owner.user), [])

    def test_a_printer_login_that_later_joins_a_school_loses_the_portal(self):
        from apps.schools.models import Membership, Role

        Membership.objects.create(school=self.school, user=self.printer, role=Role.TEACHER, is_active=True)
        self.assertEqual(partners.partners_for(self.printer), [])

    def test_a_switched_off_printer_signs_in_for_nothing(self):
        self.partner.is_active = False
        self.partner.save(update_fields=["is_active"])
        self.assertEqual(partners.partners_for(self.printer), [])

    def test_states_record_who_at_the_printer_did_it(self):
        job = self.assign()
        production.accept(self.printer, job.id)
        event = self.model().events.last()
        self.assertEqual((event.action, event.printer_user_id, event.actor_id, event.staff_user_id),
                         ("printer_accepted", self.printer.id, None, None))
