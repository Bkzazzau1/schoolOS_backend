"""Parents ordering from the school store in the app. PAY FIRST, THEN COLLECT: the order charges the family's store account at once, and
the Finance Office hands it over only once it is paid. The ordered items are HELD: they come off the stock when ordered and go back if the
order is cancelled."""

from apps.notifications.models import Notification
from apps.receivables import merging
from apps.receivables.models import AccountStatus
from apps.students.models import GuardianLink, Student

from .. import accounts, ledger, orders
from ..constants import STORE_ITEM, STORE_SALE
from ..models import ChargeStatus, OrderStatus, StoreCharge, StoreOrder
from .test_store_accounts import PRICE, StoreAccountTestCase
from apps.smartcollect.tests.base import N


class OrderTestCase(StoreAccountTestCase):
    def setUp(self):
        super().setUp()
        self.parent = self.members["parent"]
        GuardianLink.objects.filter(student=self.student).update(account_user=self.parent.user)

    def turn_on(self, value=True, who=None):
        self.client.force_authenticate((who or self.finance).user)
        return self.client.put(self.store_path("settings/"), {"parentsCanOrder": value}, format="json")

    def as_parent(self):
        self.client.force_authenticate(self.parent.user)

    def order(self, quantity=2, *, student_code=None, request_id="", items=None, expect=201):
        self.as_parent()
        response = self.client.post(
            self.store_path("shop/orders/"),
            {"studentId": student_code or self.student.student_code, "items": items or [{"itemId": "ITEM-1", "quantity": quantity}],
             "note": "For the new term", "requestId": request_id},
            format="json",
        )
        self.assertEqual(response.status_code, expect, response.content)
        return response.json()

    def placed(self, quantity=2, **kw) -> StoreOrder:
        body = self.order(quantity, **kw)
        accounts.drain()
        return StoreOrder.objects.get(id=body["order"]["id"])

    def stock(self):
        return self.stored(STORE_ITEM, "ITEM-1").payload["stock"]

    def staff(self, method, path, data=None):
        self.client.force_authenticate(self.finance.user)
        return getattr(self.client, method)(self.store_path(path), data or {}, format="json")

    def told(self, kind, who):
        return list(Notification.objects.filter(kind=kind, recipient=who))


class TurningOrderingOnTests(OrderTestCase):
    def test_parents_cannot_order_until_the_school_turns_it_on(self):
        self.as_parent()
        shop = self.client.get(self.store_path("shop/")).json()
        self.assertEqual((shop["open"], shop["items"]), (False, []))
        self.assertIn("not taking store orders", shop["closedReason"])
        self.assertEqual(self.order(expect=400)["code"], "ordering_closed")
        self.assertEqual(self.stock(), 10)

        on = self.turn_on()
        self.assertEqual((on.status_code, on.json()["parentsCanOrder"]), (200, True))
        self.as_parent()
        shop = self.client.get(self.store_path("shop/")).json()
        self.assertTrue(shop["open"])
        self.assertEqual(shop["items"], [{"id": "ITEM-1", "name": "Mathematics textbook", "price": PRICE, "available": 10}])
        self.assertEqual([c["studentId"] for c in shop["children"]], [self.student.student_code])

    def test_only_the_owner_or_finance_office_can_turn_it_on(self):
        self.assertEqual(self.turn_on(who=self.members["teacher"]).status_code, 403)
        self.assertEqual(self.turn_on(who=self.parent).status_code, 403)
        self.assertEqual(self.turn_on(value="yes").json()["code"], "invalid_setting")
        self.assertFalse(orders.settings_for(self.school).parents_can_order)

    def test_ordering_closes_when_the_school_has_no_collection_provider(self):
        self.turn_on()
        type(self.connection).objects.filter(pk=self.connection.pk).update(is_active_provider=False)
        self.assertEqual(self.order(expect=400)["code"], "ordering_closed")


class PlacingAnOrderTests(OrderTestCase):
    def setUp(self):
        super().setUp()
        self.turn_on()

    def test_an_order_charges_the_store_account_and_holds_the_items(self):
        with self.captureOnCommitCallbacks(execute=True):
            body = self.order(2)
        accounts.drain()
        order = StoreOrder.objects.get(id=body["order"]["id"])
        self.assertEqual((order.number, order.status, order.amount_minor, order.placed_by), ("ORD-000001", OrderStatus.OPEN, 2 * PRICE * N, self.parent))
        self.assertEqual(body["order"]["state"], "awaiting_payment")
        self.assertEqual(self.stock(), 8)  # held for the family: the counter and other parents see 8
        charge = order.charge
        self.assertEqual((charge.family, charge.amount_minor, charge.status, charge.sale_id), (self.family, 2 * PRICE * N, ChargeStatus.OPEN, order.sale_id))
        self.assertEqual(charge.receipt_number, "ORD-000001")
        store = self.store_account()
        self.assertEqual(store.status, AccountStatus.ACTIVE)
        self.assertNotEqual(store.account_number, self.fees_account.account_number)
        self.assertEqual(self.fees_owed(), 100_000 * N)  # school fees are untouched
        self.assertFalse(StoreOrder.objects.filter(status=OrderStatus.COLLECTED).exists())
        (note,) = self.told(orders.KIND_PLACED, self.finance)
        self.assertIn("ORD-000001", note.title)
        self.assertIn("once the family has paid", note.message)

    def test_prices_and_names_come_from_the_store_never_the_app(self):
        order = self.placed(items=[{"itemId": "ITEM-1", "quantity": 1, "unitPrice": 1, "itemName": "Free book"}])
        self.assertEqual(order.lines, [{"itemId": "ITEM-1", "itemName": "Mathematics textbook", "quantity": 1, "unitPrice": PRICE}])
        self.assertEqual(order.amount_minor, PRICE * N)

    def test_the_same_line_twice_is_one_line(self):
        order = self.placed(items=[{"itemId": "ITEM-1", "quantity": 1}, {"itemId": "ITEM-1", "quantity": 2}])
        self.assertEqual(order.lines[0]["quantity"], 3)
        self.assertEqual(self.stock(), 7)

    def test_a_parent_orders_only_for_their_own_child(self):
        stranger = self.make_family("Musa", owes=0)
        other_child = stranger.members.first().student
        self.assertEqual(self.order(student_code=other_child.student_code, expect=400)["code"], "not_your_child")
        self.assertEqual(self.order(student_code="S-NOBODY", expect=400)["code"], "not_your_child")
        Student.objects.filter(pk=self.student.pk).update(status="withdrawn")
        self.assertEqual(self.order(expect=400)["code"], "student_not_active")
        self.assertFalse(StoreOrder.objects.exists())
        self.assertEqual(self.stock(), 10)

    def test_only_a_parent_can_use_the_shop(self):
        self.client.force_authenticate(self.finance.user)
        self.assertEqual(self.client.get(self.store_path("shop/")).status_code, 403)

    def test_nothing_is_ordered_beyond_what_is_left(self):
        self.assertEqual(self.order(11, expect=400)["code"], "out_of_stock")
        self.assertEqual(self.stock(), 10)
        self.assertFalse(StoreCharge.objects.exists())
        self.placed(10)
        refused = self.order(1, expect=400)
        self.assertEqual(refused["code"], "out_of_stock")
        self.assertIn("out of stock", refused["message"])

    def test_held_items_are_not_free_at_the_counter(self):
        self.placed(9)
        self.rejected(self.sell("SALE-9", quantity=2, method="Cash"), "left in stock")
        self.ok(self.sell("SALE-9", quantity=1, method="Cash"))
        self.assertEqual(self.stock(), 0)

    def test_bad_quantities_are_refused(self):
        for quantity, code in ((0, "invalid_quantity"), (101, "invalid_quantity"), ("two", "invalid_quantity"), (True, "invalid_quantity")):
            self.assertEqual(self.order(quantity, expect=400)["code"], code)
        self.assertEqual(self.order(items=[{"itemId": "ITEM-NONE", "quantity": 1}], expect=400)["code"], "item_gone")
        self.as_parent()
        empty = self.client.post(self.store_path("shop/orders/"), {"studentId": self.student.student_code, "items": []}, format="json")
        self.assertEqual(empty.json()["code"], "empty_order")
        self.assertEqual(self.stock(), 10)

    def test_placing_the_same_order_twice_makes_one_order(self):
        first = self.order(1, request_id="REQ-1")
        again = self.order(1, request_id="REQ-1")
        self.assertEqual(first["order"]["id"], again["order"]["id"])
        self.assertEqual(StoreOrder.objects.count(), 1)
        self.assertEqual(self.stock(), 9)

    def test_store_credit_pays_for_an_order_at_once(self):
        self.placed(1)
        self.pay_into(self.store_account().account_number, PRICE + PRICE)  # one order's worth too much: store credit
        self.assertEqual(ledger.credit_balance(self.family), PRICE * N)
        with self.captureOnCommitCallbacks(execute=True):
            second = self.placed(1)
        self.assertEqual(second.charge.status, ChargeStatus.PAID)
        # Told once that it is paid and ready, and the family that it can be collected.
        self.assertEqual([n.title for n in self.told(orders.KIND_PAID, self.finance)], [f"Store order {second.number} is paid"])
        self.assertEqual(self.told(orders.KIND_PLACED, self.finance), [])
        self.assertEqual(len(self.told(orders.KIND_PAID, self.parent)), 1)
        self.as_parent()
        mine = {o["number"]: o["state"] for o in self.client.get(self.store_path("shop/")).json()["orders"]}
        self.assertEqual(mine[second.number], "ready")


class PayFirstThenCollectTests(OrderTestCase):
    def setUp(self):
        super().setUp()
        self.turn_on()
        self.order_row = self.placed(2)

    def test_an_order_is_handed_over_only_once_it_is_paid(self):
        refused = self.staff("post", f"orders/{self.order_row.id}/hand-over/")
        self.assertEqual((refused.status_code, refused.json()["code"]), (400, "not_paid"))
        self.assertIn(f"\u20a6{2 * PRICE:,}", refused.json()["message"])

        with self.captureOnCommitCallbacks(execute=True):
            self.pay_into(self.store_account().account_number, 2 * PRICE)
        listed = self.staff("get", "orders/", {"state": "ready"}).json()
        self.assertEqual(([o["number"] for o in listed["orders"]], listed["readyCount"]), (["ORD-000001"], 1))
        self.assertTrue(listed["orders"][0]["canHandOver"])
        self.assertEqual(len(self.told(orders.KIND_PAID, self.parent)), 1)
        self.assertEqual(len(self.told(orders.KIND_PAID, self.finance)), 1)

        with self.captureOnCommitCallbacks(execute=True):
            done = self.staff("post", f"orders/{self.order_row.id}/hand-over/")
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(done.json()["order"]["state"], "collected")
        self.order_row.refresh_from_db()
        self.assertEqual((self.order_row.status, self.order_row.collected_by), (OrderStatus.COLLECTED, self.finance))
        sale = self.stored(STORE_SALE, self.order_row.sale_id)
        self.assertEqual(sale.payload["method"], "Family account")
        self.assertEqual((sale.payload["amount"], sale.payload["orderNumber"], sale.payload["receiptNumber"]), (2 * PRICE, "ORD-000001", self.order_row.receipt_number))
        self.assertEqual(self.stock(), 8)  # taken off once, when it was ordered
        self.assertEqual(len(self.told(orders.KIND_COLLECTED, self.parent)), 1)
        again = self.staff("post", f"orders/{self.order_row.id}/hand-over/")
        self.assertEqual(again.json()["code"], "not_open")

    def test_a_counter_payment_also_makes_an_order_ready(self):
        paid = self.staff("post", f"charges/{self.order_row.charge_id}/payments/", {"amount": 2 * PRICE, "method": "Cash"})
        self.assertEqual(paid.status_code, 201, paid.content)
        self.assertEqual(self.staff("post", f"orders/{self.order_row.id}/hand-over/").status_code, 200)

    def test_voiding_a_handed_over_order_puts_the_items_back_and_makes_store_credit(self):
        self.pay_into(self.store_account().account_number, 2 * PRICE)
        self.staff("post", f"orders/{self.order_row.id}/hand-over/")
        sale = self.stored(STORE_SALE, self.order_row.sale_id)
        self.push(STORE_SALE, self.order_row.sale_id, {**sale.payload, "voidedReason": "Wrong size, returned"}, operation="update", who=self.finance)
        self.assertEqual(self.stock(), 10)
        self.assertEqual(ledger.credit_balance(self.family), 2 * PRICE * N)
        listed = self.staff("get", "orders/", {"state": "all"}).json()
        self.assertEqual(listed["orders"][0]["state"], "returned")

    def test_the_finance_office_sees_what_is_held(self):
        listed = self.staff("get", "orders/").json()
        self.assertEqual((listed["held"], listed["awaitingPaymentCount"], listed["parentsCanOrder"]), ({"ITEM-1": 2}, 1, True))
        self.assertEqual(listed["orders"][0]["stateLabel"], "Waiting for payment")
        self.assertEqual(self.staff("get", "orders/", {"state": "nonsense"}).json()["code"], "invalid_state")
        self.client.force_authenticate(self.parent.user)
        self.assertEqual(self.client.get(self.store_path("orders/")).status_code, 403)


class CancellingTests(OrderTestCase):
    def setUp(self):
        super().setUp()
        self.turn_on()
        self.order_row = self.placed(2)

    def cancel_as_parent(self, order=None):
        self.as_parent()
        return self.client.post(self.store_path(f"shop/orders/{(order or self.order_row).id}/cancel/"), format="json")

    def test_a_parent_cancels_an_unpaid_order_and_the_items_go_back(self):
        with self.captureOnCommitCallbacks(execute=True):
            done = self.cancel_as_parent()
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(done.json()["order"]["state"], "cancelled")
        self.assertEqual(self.stock(), 10)
        self.order_row.charge.refresh_from_db()
        self.assertEqual(self.order_row.charge.status, ChargeStatus.VOID)
        self.assertEqual(ledger.position(self.family).outstanding_minor, 0)
        self.assertEqual(self.store_account().status, AccountStatus.DORMANT)
        self.assertEqual(len(self.told(orders.KIND_CANCELLED, self.finance)), 1)
        self.assertEqual(self.cancel_as_parent().json()["code"], "not_open")

    def test_once_something_is_paid_only_the_school_can_cancel_and_it_becomes_store_credit(self):
        self.pay_into(self.store_account().account_number, PRICE)  # half paid
        self.assertEqual(self.cancel_as_parent().json()["code"], "already_paid")
        self.assertEqual(self.staff("post", f"orders/{self.order_row.id}/cancel/").json()["code"], "reason_required")
        with self.captureOnCommitCallbacks(execute=True):
            done = self.staff("post", f"orders/{self.order_row.id}/cancel/", {"reason": "Out of the right size"})
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(self.stock(), 10)
        self.assertEqual(ledger.credit_balance(self.family), PRICE * N)
        (note,) = self.told(orders.KIND_CANCELLED, self.parent)
        self.assertIn("Out of the right size", note.message)
        self.assertIn("store credit", note.message)

    def test_a_parent_cannot_touch_another_familys_order(self):
        other_parent_family = self.make_family("Musa", owes=0)
        child = other_parent_family.members.first().student
        GuardianLink.objects.filter(student=self.student).update(account_user=None)
        GuardianLink.objects.filter(student=child).update(account_user=self.parent.user)
        self.assertEqual(self.cancel_as_parent().status_code, 400)
        self.assertEqual(self.cancel_as_parent().json()["code"], "not_found")
        self.as_parent()
        self.assertEqual(self.client.get(self.store_path("shop/")).json()["orders"], [])
        self.assertEqual(self.stock(), 8)

    def test_merging_families_brings_their_orders_along(self):
        other = self.make_family("Bello2", owes=0)
        merging.merge(self.family, other, actor=self.owner, reason="Same household")
        self.order_row.refresh_from_db()
        self.assertEqual(self.order_row.family, other)


class UnpaidOrdersRunOutTests(OrderTestCase):
    """An order with nothing paid is cancelled after PAY_WITHIN_DAYS days, so its held items go back on the shelf. The family is
    reminded the day before."""

    def setUp(self):
        super().setUp()
        self.turn_on()
        self.order_row = self.placed(2)

    def age(self, days, order=None, hours=0):
        from datetime import timedelta

        from django.utils import timezone

        StoreOrder.objects.filter(pk=(order or self.order_row).pk).update(placed_at=timezone.now() - timedelta(days=days, hours=hours))

    def run_worker(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("run_collection_jobs", stdout=out)
        return out.getvalue()

    def test_a_new_order_is_left_alone(self):
        self.assertIn("unpaid store orders cancelled: 0", self.run_worker())
        self.order_row.refresh_from_db()
        self.assertEqual((self.order_row.status, self.order_row.reminded_at), (OrderStatus.OPEN, None))
        self.assertEqual(self.stock(), 8)

    def test_the_family_is_reminded_once_the_day_before(self):
        self.age(6, hours=1)
        self.run_worker()
        self.run_worker()
        (note,) = self.told(orders.KIND_REMINDER, self.parent)
        self.assertIn("please pay by", note.title)
        self.assertIn("will be cancelled", note.message)
        self.order_row.refresh_from_db()
        self.assertEqual(self.order_row.status, OrderStatus.OPEN)
        self.assertEqual(self.stock(), 8)

    def test_an_unpaid_order_is_cancelled_after_seven_days_and_its_items_go_back(self):
        self.age(7, hours=1)
        self.assertIn("unpaid store orders cancelled: 1", self.run_worker())
        self.order_row.refresh_from_db()
        self.assertEqual((self.order_row.status, self.order_row.cancel_reason, self.order_row.cancelled_by), (OrderStatus.CANCELLED, "Not paid within 7 days", None))
        self.assertEqual(self.stock(), 10)
        self.order_row.charge.refresh_from_db()
        self.assertEqual(self.order_row.charge.status, ChargeStatus.VOID)
        self.assertEqual(ledger.position(self.family).outstanding_minor, 0)
        self.assertEqual(self.store_account().status, AccountStatus.DORMANT)
        (mine,) = self.told(orders.KIND_CANCELLED, self.parent)
        self.assertIn("not paid within 7 days", mine.message)
        (theirs,) = self.told(orders.KIND_CANCELLED, self.finance)
        self.assertIn("back in stock", theirs.message)
        self.assertIn("unpaid store orders cancelled: 0", self.run_worker())  # once only

    def test_an_order_partly_or_fully_paid_is_never_cancelled_this_way(self):
        ready = self.placed(1)
        self.pay_into(self.store_account().account_number, PRICE)  # pays the first order only partly... oldest first
        self.order_row.refresh_from_db()
        self.assertEqual(ledger.paid(self.order_row.charge), PRICE * N)
        self.pay_into(self.store_account().account_number, 2 * PRICE)  # ...and now both are paid
        self.age(30)
        self.age(30, order=ready)
        partly = self.placed(1)
        self.pay_into(self.store_account().account_number, PRICE // 2)
        self.age(30, order=partly)
        self.assertIn("unpaid store orders cancelled: 0", self.run_worker())
        self.assertEqual(StoreOrder.objects.filter(status=OrderStatus.CANCELLED).count(), 0)
        self.assertEqual(self.told(orders.KIND_REMINDER, self.parent), [])

    def test_the_pay_by_date_is_shown_only_while_nothing_is_paid(self):
        self.as_parent()
        shop = self.client.get(self.store_path("shop/")).json()
        self.assertEqual(shop["payWithinDays"], 7)
        self.assertEqual(shop["orders"][0]["payBy"], orders.pay_by(self.order_row).isoformat())
        self.pay_into(self.store_account().account_number, PRICE)
        self.as_parent()
        self.assertIsNone(self.client.get(self.store_path("shop/")).json()["orders"][0]["payBy"])
