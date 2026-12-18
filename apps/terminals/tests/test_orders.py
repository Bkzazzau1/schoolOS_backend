"""A school ordering gate terminals from SkulGen, and SkulGen activating them
from its console. Terminals are an add-on: a school never activates one itself."""

from django.contrib.auth import get_user_model
from django.test import Client

from apps.staff.tests.helpers import PASSWORD, StaffTestCase
from apps.sync.models import SyncRecord

from .. import activation, store
from ..models import Terminal

ORDER_ID = "ORDER-1734567890123"


class OrderCase(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.console = Client()
        self.operator = get_user_model().objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True)
        self.console.force_login(self.operator)

    def order(self, who=None, entity_id=ORDER_ID, **over):
        payload = {"id": entity_id, "quantity": 2, "contactPhone": "0803 123 4567", "note": "Main and back gate", **over}
        return self.push(store.ORDER, entity_id, payload, who=who or self.owner)

    def cancel(self, who=None, **over):
        record = self.stored(store.ORDER, ORDER_ID)
        return self.push(store.ORDER, ORDER_ID, {**record.payload, "status": "cancelled", **over}, who=who or self.owner,
                         operation="update", base_version=record.version)

    def the_order(self):
        return self.stored(store.ORDER, ORDER_ID).payload

    def act(self, action, **fields):
        return self.console.post("/console/terminals/", {"action": action, **fields}, follow=True)


class OrderingTests(OrderCase):
    def test_the_owner_orders_and_the_server_says_who_and_when(self):
        self.ok(self.order(status="activated", orderedByName="Somebody", activatedSerials=["X"]))
        order = self.the_order()
        self.assertEqual((order["quantity"], order["contactPhone"], order["status"]), (2, "08031234567", "requested"))
        self.assertEqual((order["orderedByName"], order["activatedSerials"]), ("proprietor", []))

    def test_only_the_owner_orders_but_the_administrator_can_see_it(self):
        for role in ("administrator", "principal", "teacher"):
            self.rejected(self.order(who=self.members[role]), "role may not")
        self.ok(self.order())
        self.client.force_authenticate(self.members["administrator"].user)
        def seen(who):
            self.client.force_authenticate(who.user)
            records = self.client.get(f"/api/v1/sync/pull/?school={self.school.id}&membership={who.id}&limit=500").json()["records"]
            return [r for r in records if r["entityType"] == store.ORDER]
        self.assertEqual(len(seen(self.members["administrator"])), 1)
        self.assertEqual(seen(self.members["principal"]) + seen(self.members["teacher"]), [])

    def test_an_order_must_make_sense(self):
        for over, message in (
            ({"quantity": 0}, "between 1 and 10"), ({"quantity": 11}, "between 1 and 10"), ({"quantity": "2"}, "between 1 and 10"),
            ({"contactPhone": "123"}, "phone number"), ({"contactPhone": ""}, "phone number"),
        ):
            self.rejected(self.order(**over), message)
        self.rejected(self.order(entity_id="whatever"), "not an order number")

    def test_a_school_cannot_pile_up_orders(self):
        for n in range(3):
            self.ok(self.order(entity_id=f"ORDER-{n}0000"))
        self.rejected(self.order(entity_id="ORDER-99999"), "already have orders waiting")

    def test_the_owner_can_cancel_until_skulgen_starts_but_not_change_it(self):
        self.ok(self.order())
        self.rejected(self.cancel(status="requested", quantity=5), "can no longer be changed")
        self.ok(self.cancel())
        self.assertEqual(self.the_order()["status"], "cancelled")
        self.ok(self.order(entity_id="ORDER-2000000"))
        activation.arrange_order(self.school.id, "ORDER-2000000", "We will call on Monday")
        record = self.stored(store.ORDER, "ORDER-2000000")
        self.rejected(self.push(store.ORDER, "ORDER-2000000", {**record.payload, "status": "cancelled"}, who=self.owner,
                                operation="update", base_version=record.version), "can no longer be changed")


class ConsoleTests(OrderCase):
    def test_only_skulgen_staff_open_the_page(self):
        self.assertEqual(Client().get("/console/terminals/").status_code, 302)
        owner = Client()
        owner.force_login(self.owner.user)
        self.assertEqual(owner.get("/console/terminals/").status_code, 302)
        self.assertEqual(owner.post("/console/terminals/", {"action": "activate", "school_id": self.school.id, "serial": "ABCD1234"}).status_code, 302)
        self.assertFalse(Terminal.objects.exists())

    def test_an_order_shows_up_and_is_filled_terminal_by_terminal(self):
        self.ok(self.order())
        page = self.console.get("/console/terminals/").content.decode()
        self.assertIn("BrightGate", page)
        self.assertIn("08031234567", page)
        self.assertIn("Main and back gate", page)
        self.assertIn(">1</div><div class=\"label\">Terminal orders waiting", self.console.get("/console/").content.decode())

        self.act("activate", school_id=self.school.id, order_id=ORDER_ID, serial="ckjf201260123", name="Main gate")
        order = self.the_order()
        self.assertEqual((order["status"], order["activatedSerials"]), ("in_progress", ["CKJF201260123"]))
        self.act("activate", school_id=self.school.id, order_id=ORDER_ID, serial="CKJF201260124", name="Back gate")
        self.assertEqual(self.the_order()["status"], "activated")
        self.assertEqual(self.stored(store.TERMINAL, "CKJF201260124").payload["orderId"], ORDER_ID)
        self.assertIn("No orders waiting", self.console.get("/console/terminals/").content.decode())

    def test_skulgen_tells_the_school_it_is_arranging_or_declines_with_a_reason(self):
        self.ok(self.order())
        self.act("arrange", school_id=self.school.id, order_id=ORDER_ID, note="We will call you on Monday.")
        self.assertEqual((self.the_order()["status"], self.the_order()["statusNote"]), ("in_progress", "We will call you on Monday."))
        page = self.act("decline", school_id=self.school.id, order_id=ORDER_ID, note="").content.decode()
        self.assertIn("Say why the order is declined", page)
        self.act("decline", school_id=self.school.id, order_id=ORDER_ID, note="No network at the school yet.")
        self.assertEqual(self.the_order()["status"], "declined")
        page = self.act("arrange", school_id=self.school.id, order_id=ORDER_ID).content.decode()
        self.assertIn("already declined", page)

    def test_an_order_from_one_school_cannot_be_filled_at_another(self):
        self.ok(self.order())
        page = self.act("activate", school_id=self.other_school.id, order_id=ORDER_ID, serial="ABCD1234").content.decode()
        self.assertIn("does not exist for this school", page)
        self.assertFalse(Terminal.objects.exists())

    def test_activating_without_an_order_and_deactivating(self):
        page = self.act("activate", school_id=self.school.id, serial="ABCD1234", name="Gate").content.decode()
        self.assertIn("ABCD1234 is active for BrightGate", page)
        self.assertIn("<code>ABCD1234</code>", self.console.get("/console/terminals/").content.decode())
        self.act("deactivate", serial="abcd1234")
        self.assertTrue(SyncRecord.objects.get(entity_type=store.TERMINAL, entity_id="ABCD1234").deleted)
        self.assertIn("No terminals active yet", self.console.get("/console/terminals/").content.decode())
        self.assertIn("Choose the school", self.act("activate", serial="ABCD1234").content.decode())
