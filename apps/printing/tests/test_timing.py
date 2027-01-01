"""When an order should arrive, and SkulGen's order deadline for the term (print.md 6 "Deadlines"): an order
approved too close to the end of the term is warned and flagged, never refused."""

from datetime import timedelta

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import AcademicTerm
from apps.printing import production, timing
from apps.printing.models import PrintOrder, PrintPartner, PrintServiceSetting

from .test_production import PrinterSetup


class TimingTests(PrinterSetup):
    """PrinterSetup: a confirmed order of two report cards and one printer who prints 500 a day."""

    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()

    def timing_of(self, order_json):
        return self.detail(order_json)["timing"]

    def test_an_order_carries_its_terms_end_and_deadline(self):
        found = self.timing_of(self.order_json)
        self.assertEqual(found["termEndsOn"], self.term.ends_on.isoformat())
        self.assertEqual(found["orderBy"], (self.term.ends_on - timedelta(days=14)).isoformat())
        self.assertFalse(found["afterDeadline"])
        self.assertFalse(found["mayArriveAfterTermEnds"])

    def test_the_estimate_before_a_printer_counts_the_work_in_front_of_it(self):
        # A new draft of two cards: two days to pay and give it out, one day of printing, three on the road.
        draft = self.order()
        self.assertEqual(self.timing_of(draft)["arrivesAbout"], (self.today + timedelta(days=6)).isoformat())
        # 1,500 copies already waiting at 500 a day: four days of printing for the new one.
        PrintOrder.objects.filter(id=self.order_json["id"]).update(quantity=1500)
        self.assertEqual(self.timing_of(draft)["arrivesAbout"], (self.today + timedelta(days=9)).isoformat())
        # Another printer doubles the capacity.
        PrintPartner.objects.create(name="Kano Print", daily_capacity=500, is_active=True)
        self.assertEqual(self.timing_of(draft)["arrivesAbout"], (self.today + timedelta(days=7)).isoformat())

    def test_once_a_printer_has_it_the_estimate_is_its_due_day_then_the_road(self):
        job = self.assign(days=5)
        self.assertEqual(self.timing_of(self.order_json)["arrivesAbout"],
                         (job.due_on + timedelta(days=3)).isoformat())
        self.to_checked(job)
        self.pay_balance()
        production.dispatched(self.printer, job.id, carrier="GIG", tracking="1", note="")
        self.assertEqual(self.timing_of(self.order_json)["arrivesAbout"], (self.today + timedelta(days=3)).isoformat())
        self.act(self.order_json, "confirm-delivery", {})
        self.assertIsNone(self.timing_of(self.order_json)["arrivesAbout"])

    def test_no_estimate_without_a_printer_with_a_daily_capacity(self):
        PrintPartner.objects.update(daily_capacity=0)
        self.assertIsNone(self.timing_of(self.order())["arrivesAbout"])

    def test_an_order_after_the_deadline_is_warned_and_flagged_but_not_refused(self):
        AcademicTerm.objects.filter(id=self.term.id).update(ends_on=self.today + timedelta(days=5))
        late = self.order()
        found = self.timing_of(late)
        self.assertTrue(found["afterDeadline"])
        self.assertTrue(found["mayArriveAfterTermEnds"])
        approved = self.approved(late)
        self.assertEqual(approved["state"], "awaiting_payment")
        event = PrintOrder.objects.get(id=late["id"]).events.get(action="approved")
        self.assertTrue(event.detail["afterDeadline"])
        order = PrintOrder.objects.get(id=late["id"])
        self.assertIn("after_deadline", production.flags(order, None))
        # The first order was approved before the term's end moved: it keeps the end it was checked with.
        self.assertNotIn("after_deadline", production.flags(self.model(), None))
        board = Client()
        board.force_login(self.staff_user)
        self.assertContains(board.get(reverse("console:print_board")), "Ordered after the term&#x27;s deadline")

    def test_skulgen_sets_the_deadline_and_the_days_on_the_road(self):
        board = Client()
        board.force_login(self.staff_user)
        url = reverse("console:print_board")
        self.assertContains(board.get(url), 'name="deadline_days"')
        response = board.post(url, {"action": "timing", "deadline_days": "21", "delivery_days": "5"}, follow=True)
        self.assertContains(response, "Orders are due 21 days before a school&#x27;s term ends")
        setting = PrintServiceSetting.objects.get()
        self.assertEqual((setting.deadline_days, setting.delivery_days, setting.changed_by),
                         (21, 5, self.staff_user))
        self.assertEqual(self.timing_of(self.order_json)["orderBy"],
                         (self.term.ends_on - timedelta(days=21)).isoformat())
        for bad in ({"deadline_days": "-1", "delivery_days": "3"}, {"deadline_days": "x", "delivery_days": "3"},
                    {"deadline_days": "14", "delivery_days": "61"}):
            response = board.post(url, {"action": "timing", **bad}, follow=True)
            self.assertContains(response, "Give the deadline as 0 to 120 days")
        self.assertEqual(PrintServiceSetting.objects.get().deadline_days, 21)
        outsider = Client()
        outsider.force_login(self.owner.user)
        outsider.post(url, {"action": "timing", "deadline_days": "1", "delivery_days": "1"})
        self.assertEqual(PrintServiceSetting.objects.get().deadline_days, 21)

    def test_blank_sheets_have_no_deadline(self):
        order = self.model()
        order.term_ends_on = None
        self.assertIsNone(timing.order_by(order))
        self.assertFalse(timing.after_deadline(order))
