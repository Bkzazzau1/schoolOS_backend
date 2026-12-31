"""An order's life (apps/printing/states.py): only the listed moves, by those allowed to make them."""

import uuid

from django.test import TestCase
from django.utils import timezone

from apps.core.errors import Rejected
from apps.printing import states
from apps.printing.constants import State
from apps.printing.models import PrintOrder, PrintOrderEvent, PrintProduct
from apps.schools.models import Membership, Role, School


class StateTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        self.school = School.objects.create(name="BrightGate", slug=f"bg-{uuid.uuid4().hex[:6]}")
        owner = Membership.objects.create(
            user=get_user_model().objects.create_user("owner@bg.ng", "a-long-test-password-1"), school=self.school,
            role=Role.PROPRIETOR,
        )
        product = PrintProduct.objects.get(code="report_card")
        # Approved and paid in full, so only the moves themselves are tested here (test_unpaid... checks the money).
        self.order = PrintOrder.objects.create(school=self.school, reference="PR-00001", product=product,
                                               request_id="r1", created_by=owner, approved_at=timezone.now(),
                                               total_minor=100000, deposit_minor=50000, paid_minor=100000)

    def at(self, state):
        self.order.state = state
        self.order.held_from = ""
        return self.order

    def test_the_whole_way_through(self):
        path = [
            (State.AWAITING_APPROVAL, states.SCHOOL), (State.AWAITING_PAYMENT, states.SCHOOL),
            (State.CONFIRMED, states.SERVER), (State.ASSIGNED, states.STAFF), (State.IN_PRODUCTION, states.PRINTER),
            (State.QUALITY_CHECK, states.PRINTER), (State.DISPATCHED, states.PRINTER), (State.DELIVERED, states.SCHOOL),
            (State.CLOSED, states.SCHOOL),
        ]
        for to_state, by in path:
            states.move(self.order, to_state, by=by, action="moved")
        self.assertEqual(self.order.state, State.CLOSED)
        events = list(PrintOrderEvent.objects.filter(order=self.order).values_list("from_state", "to_state"))
        self.assertEqual(events[0], (State.DRAFT, State.AWAITING_APPROVAL))
        self.assertEqual(len(events), len(path))

    def test_anything_else_is_refused(self):
        refused = [
            (State.DRAFT, State.AWAITING_PAYMENT, states.SCHOOL),  # approving a draft
            (State.AWAITING_PAYMENT, State.CONFIRMED, states.SCHOOL),  # the school cannot say it paid
            (State.CONFIRMED, State.ASSIGNED, states.SCHOOL),
            (State.CONFIRMED, State.ASSIGNED, states.PRINTER),
            (State.IN_PRODUCTION, State.CANCELLED, states.SCHOOL),
            (State.QUALITY_CHECK, State.CANCELLED, states.SCHOOL),
            (State.DISPATCHED, State.CANCELLED, states.SCHOOL),
            (State.CLOSED, State.DRAFT, states.STAFF),
            (State.CANCELLED, State.DRAFT, states.STAFF),
            (State.DISPUTED, State.CLOSED, states.SCHOOL),
        ]
        for from_state, to_state, by in refused:
            with self.assertRaises(Rejected, msg=f"{from_state} -> {to_state} by {by}"):
                states.move(self.at(from_state), to_state, by=by, action="moved")

    def test_the_school_cancels_only_before_printing_starts(self):
        for state in (State.DRAFT, State.AWAITING_APPROVAL, State.AWAITING_PAYMENT, State.CONFIRMED, State.ASSIGNED):
            self.assertTrue(states.school_may_cancel(self.at(state)), state)
        for state in (State.IN_PRODUCTION, State.QUALITY_CHECK, State.DISPATCHED, State.DELIVERED, State.CLOSED):
            self.assertFalse(states.school_may_cancel(self.at(state)), state)

    def test_unpaid_orders_are_not_confirmed_or_sent_out_unless_skulgen_says_why(self):
        self.order.paid_minor = 0
        with self.assertRaisesMessage(Rejected, "deposit"):
            states.move(self.at(State.AWAITING_PAYMENT), State.CONFIRMED, by=states.STAFF, action="moved")
        self.order.paid_minor = 50000
        states.move(self.at(State.AWAITING_PAYMENT), State.CONFIRMED, by=states.SERVER, action="moved")
        with self.assertRaisesMessage(Rejected, "balance"):
            states.move(self.at(State.QUALITY_CHECK), State.DISPATCHED, by=states.PRINTER, action="moved")
        self.order.balance_waived_reason = "Pays on delivery"
        states.move(self.at(State.QUALITY_CHECK), State.DISPATCHED, by=states.PRINTER, action="moved")
        self.order.paid_minor, self.order.deposit_waived_reason = 0, "Known school"
        states.move(self.at(State.AWAITING_PAYMENT), State.CONFIRMED, by=states.STAFF, action="moved")
        self.assertEqual(self.order.state, State.CONFIRMED)

    def test_skulgen_holds_an_order_and_sends_it_back_where_it_was(self):
        with self.assertRaises(Rejected):
            states.move(self.at(State.CONFIRMED), State.ON_HOLD, by=states.SCHOOL, action="held")
        states.move(self.at(State.CONFIRMED), State.ON_HOLD, by=states.STAFF, action="held")
        self.assertEqual((self.order.state, self.order.held_from), (State.ON_HOLD, State.CONFIRMED))
        with self.assertRaises(Rejected):
            states.move(self.order, State.IN_PRODUCTION, by=states.STAFF, action="released")
        states.move(self.order, State.CONFIRMED, by=states.STAFF, action="released")
        self.assertEqual((self.order.state, self.order.held_from), (State.CONFIRMED, ""))
        with self.assertRaises(Rejected):
            states.move(self.at(State.DRAFT), State.ON_HOLD, by=states.STAFF, action="held")
