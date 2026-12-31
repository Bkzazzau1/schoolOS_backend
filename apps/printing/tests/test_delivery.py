"""After an order goes out (docs/features/print.md 6; step 8): the school confirms it arrived or reports a problem,
SkulGen answers the problem, and SkulGen may cancel an order at any time before it is closed. The school never sees
which printer made its cards, nor what the printer said to SkulGen."""

from apps.printing import delivery, payments, production
from apps.printing.constants import State
from apps.printing.models import PrintDispute, PrintOrder, PrintPayment

from .test_production import PrinterSetup, png_bytes


class DeliveryTests(PrinterSetup):
    def setUp(self):
        super().setUp()
        self.job = self.assign()

    def send_out(self):
        production.accept(self.printer, self.job.id)
        production.start(self.printer, self.job.id)
        production.quality_checked(self.printer, self.job.id, photo=png_bytes(), photo_type="image/png",
                                   note="Zaria Press: two cards smudged, reprinted")
        self.pay_balance()
        production.dispatched(self.printer, self.job.id, carrier="GIG Logistics", tracking="WB-123",
                              note="Two boxes")

    def test_the_school_follows_delivery_without_seeing_the_printer(self):
        on_the_way = self.detail(self.order_json)
        self.assertEqual(on_the_way["delivery"]["dueOn"], self.job.due_on.isoformat())
        self.assertIsNone(on_the_way["delivery"]["dispatchedAt"])
        production.decline(self.printer, self.job.id, "Zaria Press is too busy this week")
        self.job = self.assign()
        self.send_out()
        body = self.detail(self.order_json)
        self.assertEqual(body["state"], "dispatched")
        self.assertEqual((body["delivery"]["carrier"], body["delivery"]["tracking"], body["delivery"]["note"]),
                         ("GIG Logistics", "WB-123", "Two boxes"))
        self.assertTrue(body["may"]["confirmDelivery"])
        text = str(body)
        for hidden in ("Zaria", "zariapress", "ade@", "too busy", "smudged", str(self.partner.id), str(self.job.id)):
            self.assertNotIn(hidden, text)
        for event in body["events"]:
            if event["action"] in ("printer_accepted", "printer_declined", "quality_checked", "dispatched"):
                self.assertEqual(event["by"], "SkulGen")

    def test_the_school_confirms_it_arrived_and_skulgen_closes_it(self):
        self.send_out()
        body = self.act(self.order_json, "confirm-delivery", {"note": "All boxes in"})
        self.assertEqual(body["state"], "delivered")
        self.assertIsNotNone(body["delivery"]["deliveredAt"])
        self.assertFalse(body["may"]["confirmDelivery"])
        self.assertTrue(body["may"]["reportProblem"])
        delivery.close(self.staff_user, self.order_json["id"])
        self.assertEqual(self.model().state, State.CLOSED)

    def test_only_an_order_on_its_way_is_confirmed(self):
        response = self.post(f"orders/{self.order_json['id']}/confirm-delivery/", {})
        self.assertEqual(response.status_code, 422, response.content)

    def test_a_teacher_cannot_confirm_or_report(self):
        self.send_out()
        teacher = self.members["teacher"]
        for action in ("confirm-delivery", "report-problem"):
            response = self.post(f"orders/{self.order_json['id']}/{action}/",
                                 {"kind": "missing", "description": "x"}, who=teacher)
            self.assertIn(response.status_code, (403, 404), response.content)
        self.assertEqual(self.model().state, State.DISPATCHED)

    def test_a_problem_is_reported_and_answered(self):
        self.send_out()
        response = self.post(f"orders/{self.order_json['id']}/report-problem/", {"kind": "missing"})
        self.assertEqual(response.status_code, 422, response.content)
        response = self.post(f"orders/{self.order_json['id']}/report-problem/", {"kind": "lost", "description": "x"})
        self.assertEqual(response.status_code, 422, response.content)
        body = self.act(self.order_json, "report-problem",
                        {"kind": "missing", "description": "Primary 5A's box had 1 card, not 2"})
        self.assertEqual(body["state"], "disputed")
        self.assertEqual((body["problem"]["kind"], body["problem"]["status"]), ("missing", "open"))
        self.assertFalse(body["may"]["reportProblem"])
        self.assertIn("problem", production.flags(self.model(), production.current_job(self.model())))

        delivery.resolve_problem(self.staff_user, self.order_json["id"], "resolved",
                                 "The missing card was sent by courier on Monday.")
        body = self.detail(self.order_json)
        self.assertEqual(body["state"], "closed")
        self.assertEqual((body["problem"]["status"], body["problem"]["outcome"]), ("resolved", "resolved"))
        self.assertEqual(body["problem"]["resolution"], "The missing card was sent by courier on Monday.")
        self.assertEqual(PrintDispute.objects.count(), 1)

    def test_skulgen_must_say_what_it_did(self):
        self.send_out()
        self.act(self.order_json, "report-problem", {"kind": "damaged", "description": "Wet box"})
        from apps.core.errors import Rejected

        with self.assertRaisesMessage(Rejected, "Choose what SkulGen did"):
            delivery.resolve_problem(self.staff_user, self.order_json["id"], "shrug", "x")
        with self.assertRaisesMessage(Rejected, "Say what SkulGen did"):
            delivery.resolve_problem(self.staff_user, self.order_json["id"], "no_action", "  ")
        self.assertEqual(self.model().state, State.DISPUTED)

    def test_skulgen_marks_delivered_for_a_school_that_phoned(self):
        self.send_out()
        delivery.mark_delivered(self.staff_user, self.order_json["id"], "Head teacher phoned")
        self.assertEqual(self.model().state, State.DELIVERED)

    def test_cancelling_a_paid_order_records_the_money_to_return(self):
        PrintOrder.objects.filter(id=self.order_json["id"]).update(paid_minor=310000)
        delivery.staff_cancel(self.staff_user, self.order_json["id"], "School closed for the term")
        order = self.model()
        self.assertEqual(order.state, State.CANCELLED)
        self.assertEqual(order.printer_jobs.get().status, "withdrawn")
        returned = order.events.get(action="money_to_return")
        self.assertEqual(returned.detail["paidMinor"], 310000)
        self.assertFalse(production.files_open(order.printer_jobs.get()))

    def test_cancelling_closes_an_open_checkout(self):
        PrintPayment.objects.create(order=self.model(), reference="skp-test-open",
                                    method="paystack", part="balance", amount_minor=310000, currency="NGN",
                                    status="pending", initiated_by=self.owner)
        delivery.staff_cancel(self.staff_user, self.order_json["id"], "Duplicate order")
        self.assertEqual(PrintPayment.objects.get(reference="skp-test-open").status, "cancelled")

    def test_a_closed_order_is_not_cancelled(self):
        self.send_out()
        self.act(self.order_json, "confirm-delivery", {})
        delivery.close(self.staff_user, self.order_json["id"])
        from apps.core.errors import Rejected

        with self.assertRaisesMessage(Rejected, "no longer be cancelled"):
            delivery.staff_cancel(self.staff_user, self.order_json["id"], "Too late")

    def test_hold_needs_a_reason_and_release_goes_back(self):
        from apps.core.errors import Rejected

        with self.assertRaisesMessage(Rejected, "Say why"):
            delivery.hold(self.staff_user, self.order_json["id"], " ")
        delivery.hold(self.staff_user, self.order_json["id"], "Checking the class list with the school")
        self.assertEqual(self.model().state, State.ON_HOLD)
        self.assertEqual(self.detail(self.order_json)["state"], "on_hold")
        delivery.release(self.staff_user, self.order_json["id"])
        self.assertEqual(self.model().state, State.ASSIGNED)
        with self.assertRaisesMessage(Rejected, "not on hold"):
            delivery.release(self.staff_user, self.order_json["id"])

    def test_a_waived_deposit_order_still_needs_its_balance(self):
        self.assertEqual(payments.balance_due(self.model()), self.model().total_minor)
