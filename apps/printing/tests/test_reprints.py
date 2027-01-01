"""Reprints as linked orders (print.md 6): who pays follows whose fault it was. The school reprints its own mistake
at the normal price; SkulGen reprints the printer's mistake, or damage on the way, free to the school."""

from django.test import Client
from django.urls import reverse
from rest_framework.exceptions import PermissionDenied

from apps.core.errors import Rejected
from apps.printing import production, reprints
from apps.printing.constants import ReprintReason, State
from apps.printing.models import PrintOrder, PrintSchoolSetting

from .test_production import PrinterSetup


class ReprintTests(PrinterSetup):
    def setUp(self):
        super().setUp()
        self.amina = self.pupil_id("Amina")
        self.musa = self.pupil_id("Musa")

    def pupil_id(self, name) -> str:
        return self.model().items.get(student_name__startswith=name).student_id

    def arrive(self, state=State.DELIVERED, order_id=None):
        PrintOrder.objects.filter(id=order_id or self.order_json["id"]).update(state=state)

    def reprint(self, status=200, who=None, order_id=None, **over):
        self._requests += 1
        body = {"requestId": f"reprint-{self._requests}", "studentIds": [self.amina], **over}
        response = self.post(f"orders/{order_id or self.order_json['id']}/reprint/", body, who=who)
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def console(self, order_id=None, **form):
        page = Client()
        page.force_login(self.staff_user)
        return page.post(reverse("console:print_order", args=[order_id or self.order_json["id"]]),
                         {"action": "reprint", **form})

    def test_the_school_reprints_its_own_mistake_at_the_normal_price(self):
        self.assertFalse(self.detail(self.order_json)["may"]["reprint"])
        self.arrive()
        self.assertTrue(self.detail(self.order_json)["may"]["reprint"])
        made = self.reprint(requestId="wrong-name", note="The surname was spelt wrong")
        self.assertEqual((made["state"], made["quantity"], made["isReprint"]), (State.DRAFT, 1, True))
        self.assertEqual(made["reprint"]["of"]["reference"], self.order_json["reference"])
        self.assertEqual((made["reprint"]["reason"], made["reprint"]["free"]), (ReprintReason.SCHOOL_ERROR, False))
        # Only the pupils chosen are in it.
        self.assertEqual([p["studentId"] for p in made["check"]["pupils"]], [self.amina])
        self.assertEqual(made["check"]["leftOut"], 0)
        price = made["price"]
        self.assertFalse(price["free"])
        self.assertGreater(price["deliveryMinor"], 0)
        self.assertEqual(price["totalMinor"], price["unitPriceMinor"] + price["setupMinor"] + price["deliveryMinor"])
        # Tapping twice makes one reprint.
        again = self.reprint(requestId="wrong-name")
        self.assertEqual(again["id"], made["id"])
        self.assertEqual(PrintOrder.objects.filter(reprint_of_id=self.order_json["id"]).count(), 1)
        original = self.detail(self.order_json)
        self.assertEqual([r["reference"] for r in original["reprints"]], [made["reference"]])
        self.assertIsNone(original["reprint"])
        self.assertEqual(self.model().events.last().action, "reprint_made")
        # It is checked, sent and approved like any order, and paid for.
        ready = self.made(made)
        approved = self.act(made, "approve", {"expectedTotalMinor": ready["price"]["totalMinor"]})
        self.assertEqual(approved["state"], State.AWAITING_PAYMENT)

    def test_a_reprint_keeps_to_its_pupils_and_the_choices_of_the_order_it_reprints(self):
        self.arrive()
        made = self.reprint()
        refused = self.post(f"orders/{made['id']}/include/", {"studentId": self.musa})
        self.assertEqual(refused.status_code, 422, refused.content)
        self.assertIn("not in this order", refused.json()["message"])
        refused = self.post(f"orders/{made['id']}/change/", {"note": "More"})
        self.assertEqual(refused.status_code, 422)
        self.assertIn("Cancel it and make another", refused.json()["message"])
        self.assertEqual((made["may"]["change"], made["may"]["pupils"]), (False, True))
        # Checking it again reads the rosters again and still keeps only the chosen pupils.
        checked = self.act(made, "check")
        self.assertEqual((checked["quantity"], len(checked["check"]["pupils"])), (1, 1))
        # A chosen pupil can still be left out, and put back.
        left = self.act(made, "leave-out", {"studentId": self.amina, "reason": "Card is fine after all"})
        self.assertEqual(left["quantity"], 0)
        self.assertEqual(self.act(made, "include", {"studentId": self.amina})["quantity"], 1)
        # An ordinary draft may change as before.
        self.assertTrue(self.order()["may"]["change"])

    def test_only_an_order_that_has_arrived_and_pupils_it_printed(self):
        self.assertIn("arrived", self.reprint(status=422)["message"])
        self.arrive(State.CLOSED)
        self.assertIn("Choose the pupils", self.reprint(status=422, studentIds=[])["message"])
        self.assertIn("only pupils the order printed", self.reprint(status=422, studentIds=["stranger"])["message"])
        order = self.model()
        order.items.filter(student_id=self.musa).update(left_out=True, left_out_reason="Left the school")
        self.assertIn("only pupils the order printed", self.reprint(status=422, studentIds=[self.musa])["message"])
        self.reprint()

    def test_nobody_but_whoever_prepares_orders(self):
        self.arrive()
        self.reprint(status=403, who=self.members["teacher"])
        self.reprint(status=403, who=self.other_owner)
        self.assertEqual(PrintOrder.objects.filter(reprint_of__isnull=False).count(), 0)

    def test_skulgen_reprints_the_printers_mistake_free_and_it_is_confirmed_once_approved(self):
        self.arrive(State.DISPUTED)
        response = self.console(request_id="free-1", reason=ReprintReason.PRINTER_ERROR, student_ids=[self.musa],
                                note="Faded colours")
        made = PrintOrder.objects.get(reprint_of_id=self.order_json["id"])
        self.assertRedirects(response, reverse("console:print_order", args=[made.id]), fetch_redirect_response=False)
        self.assertEqual((made.reprint_reason, made.created_by_id, made.quantity), (ReprintReason.PRINTER_ERROR,
                                                                                    self.owner.id, 1))
        self.assertEqual(made.events.get(action="created").staff_user_id, self.staff_user.id)
        school_view = self.detail({"id": str(made.id)})
        price = school_view["price"]
        self.assertEqual((price["totalMinor"], price["deliveryMinor"], price["free"]), (0, 0, True))
        self.assertTrue(school_view["reprint"]["free"])
        ready = self.made(school_view)
        approved = self.act(school_view, "approve", {"expectedTotalMinor": 0})
        self.assertEqual(approved["state"], State.CONFIRMED)
        made.refresh_from_db()
        self.assertEqual((made.total_minor, made.deposit_minor, made.package_id), (0, 0, None))
        self.assertGreater(made.cost_minor, 0)  # SkulGen still pays the printer, and recovers it from them
        self.assertIn("free_reprint", production.flags(made, None))
        self.assertNotIn("free_reprint", production.flags(self.model(), None))
        self.assertEqual(ready["files"]["status"], "ready")
        # The console's page shows where it came from; the original lists it.
        page = Client()
        page.force_login(self.staff_user)
        self.assertContains(page.get(reverse("console:print_order", args=[made.id])), "Free to the school")
        self.assertContains(page.get(reverse("console:print_order", args=[self.order_json["id"]])), made.reference)
        # Sending the same form twice makes one reprint.
        self.console(request_id="free-1", reason=ReprintReason.PRINTER_ERROR, student_ids=[self.musa])
        self.assertEqual(PrintOrder.objects.filter(reprint_of_id=self.order_json["id"]).count(), 1)

    def test_skulgen_says_why_and_only_staff_reprint_in_the_console(self):
        self.arrive()
        self.console(request_id="r-1", reason="", student_ids=[self.amina])
        self.assertFalse(PrintOrder.objects.filter(reprint_of__isnull=False).exists())
        for user in (self.owner.user, self.printer):
            outsider = Client()
            outsider.force_login(user)
            response = outsider.post(reverse("console:print_order", args=[self.order_json["id"]]),
                                     {"action": "reprint", "request_id": "r-2", "reason": "printer_error",
                                      "student_ids": [self.amina]})
            self.assertEqual(response.status_code, 302)
            self.assertIn("/admin/login/", response.url)
        self.assertFalse(PrintOrder.objects.filter(reprint_of__isnull=False).exists())
        with self.assertRaises(PermissionDenied):
            reprints.staff_reprint(self.owner.user, self.order_json["id"], {
                "requestId": "r-3", "reason": "printer_error", "studentIds": [self.amina]})

    def test_a_reprint_for_someone_who_has_gone_is_in_the_owners_name_and_not_while_printing_is_off(self):
        self.arrive()
        PrintOrder.objects.filter(id=self.order_json["id"]).update(created_by=self.admin)
        self.admin.is_active = False
        self.admin.save(update_fields=["is_active"])
        made = reprints.staff_reprint(self.staff_user, self.order_json["id"], {
            "requestId": "gone-1", "reason": ReprintReason.DELIVERY_DAMAGE, "studentIds": [self.amina]})
        self.assertEqual((made.created_by_id, made.quantity), (self.owner.id, 1))
        PrintSchoolSetting.objects.filter(school=self.school).update(enabled=False)
        with self.assertRaisesMessage(Rejected, "switched off"):
            reprints.staff_reprint(self.staff_user, self.order_json["id"], {
                "requestId": "off-1", "reason": ReprintReason.DELIVERY_DAMAGE, "studentIds": [self.amina]})

    def test_blank_sheets_are_reprinted_by_number_a_free_one_at_most_as_many(self):
        blank = self.order(product="answer_sheet", sheetKind="blank", quantity=500, subject="Basic Science",
                           termId="", classIds=[])
        self.arrive(order_id=blank["id"])
        with self.assertRaisesMessage(Rejected, "1 to 500"):
            reprints.staff_reprint(self.staff_user, blank["id"], {
                "requestId": "b-1", "reason": ReprintReason.DELIVERY_DAMAGE, "quantity": 501})
        free = reprints.staff_reprint(self.staff_user, blank["id"], {
            "requestId": "b-2", "reason": ReprintReason.DELIVERY_DAMAGE, "quantity": "40"})
        self.assertEqual((free.quantity, free.sheet_kind, free.sheet_subject), (40, "blank", "Basic Science"))
        self.assertEqual(self.detail({"id": str(free.id)})["price"]["totalMinor"], 0)
        paid = self.reprint(order_id=blank["id"], studentIds=None, quantity=600)
        self.assertEqual(paid["quantity"], 600)
        self.assertGreater(paid["price"]["totalMinor"], 0)
        self.assertIn("1 to 20,000", self.reprint(status=422, order_id=blank["id"], quantity=0)["message"])
