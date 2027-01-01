"""Every move an order may make, and who may make it. Anything not listed here is refused (print.md 6).

    draft -> awaiting_approval -> awaiting_payment -> confirmed -> assigned -> in_production
          -> quality_check -> dispatched -> delivered -> closed
    side: cancelled, on_hold, disputed

Who moves: the school (its people, as access.py allows), SkulGen staff (the console), the printer (their portal)
and the server itself (a payment arriving, files that could not be made). The school may cancel only before
printing starts; after that only SkulGen may. Steps not built yet (printers, delivery) use the moves already listed
here, so nothing about the order's life changes when they come.

Money is checked here too, whoever moves the order (print.md 7): it is confirmed only once its deposit is paid, and
sent out only once all of it is, unless SkulGen staff accepted it without, saying why.

An order of plastic ID cards makes its cards valid when it is delivered, and cancels them when it goes back to draft
or is cancelled (id_card_orders.after_move).
"""

from django.utils import timezone

from apps.core.errors import Rejected

from .constants import ProductKind, State
from .models import PrintOrder, PrintOrderEvent

SCHOOL, STAFF, PRINTER, SERVER = "school", "staff", "printer", "server"

_S = State

MOVES: dict[tuple[str, str], frozenset[str]] = {
    (_S.DRAFT, _S.AWAITING_APPROVAL): frozenset({SCHOOL}),
    (_S.DRAFT, _S.CANCELLED): frozenset({SCHOOL, STAFF}),
    (_S.AWAITING_APPROVAL, _S.DRAFT): frozenset({SCHOOL, SERVER}),
    (_S.AWAITING_APPROVAL, _S.AWAITING_PAYMENT): frozenset({SCHOOL}),
    (_S.AWAITING_APPROVAL, _S.CANCELLED): frozenset({SCHOOL, STAFF}),
    # A deposit arrives (step 7), or SkulGen staff accept the order without one, giving a reason.
    (_S.AWAITING_PAYMENT, _S.CONFIRMED): frozenset({SERVER, STAFF}),
    # The approver takes back an approval nothing was paid on (to approve it again at a new price, say).
    (_S.AWAITING_PAYMENT, _S.AWAITING_APPROVAL): frozenset({SCHOOL, STAFF}),
    (_S.AWAITING_PAYMENT, _S.CANCELLED): frozenset({SCHOOL, STAFF}),
    (_S.CONFIRMED, _S.ASSIGNED): frozenset({STAFF}),
    (_S.CONFIRMED, _S.CANCELLED): frozenset({SCHOOL, STAFF}),
    (_S.ASSIGNED, _S.IN_PRODUCTION): frozenset({PRINTER, STAFF}),
    # The printer declined it: SkulGen assigns another.
    (_S.ASSIGNED, _S.CONFIRMED): frozenset({PRINTER, STAFF}),
    (_S.ASSIGNED, _S.CANCELLED): frozenset({SCHOOL, STAFF}),
    (_S.IN_PRODUCTION, _S.QUALITY_CHECK): frozenset({PRINTER, STAFF}),
    (_S.IN_PRODUCTION, _S.CANCELLED): frozenset({STAFF}),
    (_S.QUALITY_CHECK, _S.IN_PRODUCTION): frozenset({PRINTER, STAFF}),
    (_S.QUALITY_CHECK, _S.DISPATCHED): frozenset({PRINTER, STAFF}),
    (_S.QUALITY_CHECK, _S.CANCELLED): frozenset({STAFF}),
    (_S.DISPATCHED, _S.DELIVERED): frozenset({SCHOOL, STAFF}),
    (_S.DISPATCHED, _S.DISPUTED): frozenset({SCHOOL, STAFF}),
    (_S.DELIVERED, _S.CLOSED): frozenset({SCHOOL, STAFF, SERVER}),
    (_S.DELIVERED, _S.DISPUTED): frozenset({SCHOOL, STAFF}),
    (_S.DISPUTED, _S.CLOSED): frozenset({STAFF}),
}

#: SkulGen staff may put any of these on hold, then send it back to where it was, or cancel it.
HOLDABLE = frozenset({
    _S.AWAITING_PAYMENT, _S.CONFIRMED, _S.ASSIGNED, _S.IN_PRODUCTION, _S.QUALITY_CHECK, _S.DISPATCHED,
})

#: Nothing moves an order out of these.
FINAL = frozenset({_S.CLOSED, _S.CANCELLED})


def may_move(order: PrintOrder, to_state: str, by: str) -> bool:
    if order.state == _S.ON_HOLD:
        return by == STAFF and to_state in {order.held_from, _S.CANCELLED}
    if to_state == _S.ON_HOLD:
        return by == STAFF and order.state in HOLDABLE
    return by in MOVES.get((order.state, to_state), frozenset())


def school_may_cancel(order: PrintOrder) -> bool:
    return may_move(order, _S.CANCELLED, SCHOOL)


def deposit_settled(order: PrintOrder) -> bool:
    return bool(order.deposit_waived_reason) or (
        order.approved_at is not None and order.paid_minor >= (order.deposit_minor or 0)
    )


def balance_settled(order: PrintOrder) -> bool:
    return bool(order.balance_waived_reason) or (
        order.approved_at is not None and order.paid_minor >= (order.total_minor or 0)
    )


def _money_refuses(order: PrintOrder, to_state: str) -> str:
    if to_state == _S.CONFIRMED and not deposit_settled(order):
        return "The deposit has not been paid, so the order cannot be confirmed yet."
    if to_state == _S.DISPATCHED and not balance_settled(order):
        return "The balance has not been paid, so the order cannot be sent out yet."
    return ""


def move(order: PrintOrder, to_state: str, *, by: str, action: str, actor=None, staff_user=None, printer_user=None,
         reason: str = "", detail: dict | None = None) -> PrintOrderEvent:
    """Move the order and record it. The caller holds the order's row lock (services.locked) in a transaction."""
    if not may_move(order, to_state, by):
        raise Rejected(
            f"An order that is {State(order.state).label.lower()} cannot become {State(to_state).label.lower()}."
        )
    unpaid = _money_refuses(order, to_state)
    if unpaid:
        raise Rejected(unpaid)
    from_state = order.state
    order.held_from = from_state if to_state == _S.ON_HOLD else ""
    order.state = to_state
    order.save(update_fields=["state", "held_from", "updated_at"])
    event = record(order, action, actor=actor, staff_user=staff_user, printer_user=printer_user, reason=reason,
                   detail=detail, from_state=from_state, to_state=to_state)
    if to_state in (_S.DELIVERED, _S.DRAFT, _S.CANCELLED) and order.product.kind == ProductKind.ID_CARD:
        # Plastic ID cards are valid once delivered; ones that never will be are cancelled.
        from . import id_card_orders  # here, not at the top: it moves orders with this module

        id_card_orders.after_move(order, to_state)
    if from_state == _S.ON_HOLD:
        # A checkout paid while SkulGen held the order: released, it is confirmed at once.
        confirm_if_paid(order)
    return event


def record(order: PrintOrder, action: str, *, actor=None, staff_user=None, printer_user=None, reason: str = "",
           detail: dict | None = None, from_state: str = "", to_state: str = "") -> PrintOrderEvent:
    """Something that happened to the order without moving it (a pupil left out, the files made)."""
    return PrintOrderEvent.objects.create(
        order=order, action=action, from_state=from_state, to_state=to_state, actor=actor, staff_user=staff_user,
        printer_user=printer_user, reason=reason, detail=detail or {}, at=timezone.now(),
    )


def confirm_if_paid(order: PrintOrder) -> PrintOrderEvent | None:
    """The server confirms an approved order as soon as its deposit is in (at once, when none is due). Never one
    priced with placeholder prices: nobody pays those."""
    if order.state != _S.AWAITING_PAYMENT or order.prices_placeholder or not deposit_settled(order):
        return None
    return move(order, _S.CONFIRMED, by=SERVER, action="confirmed",
                detail={"paidMinor": order.paid_minor, "depositMinor": order.deposit_minor or 0})
