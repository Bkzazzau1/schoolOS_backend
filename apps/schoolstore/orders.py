"""Parents ordering from the school store in the app. PAY FIRST, THEN COLLECT, and the ordered items are HELD.

The rules, each enforced here:

* A parent orders only for one of their own children: a student whose guardian record is linked to the parent's signed-in account, and
  who is at the school now. Never for anyone else's child, whatever the app sends.
* Prices and names come from the store's own item records, never from the app.
* Placing an order charges the family's STORE account at once (`ledger.put_on_account`): the family gets its store account number to pay
  into, any store credit it has pays first, and school fees never see any of it.
* The ordered items come off the store's stock when the order is placed - stock is what is still free to sell - so the counter and other
  parents see fewer. Cancelling puts them back.
* The Finance Office hands an order over only once it is fully paid. Handing over writes the store's own sale record (with the order's
  `sale_id`), so the order is in the store's sales like any other sale; voiding that sale later puts the items back and makes what was
  paid store credit.
* A parent can cancel an order while nothing has been paid towards it. The Finance Office can cancel any order not yet collected, with a
  reason; whatever was paid becomes the family's store credit.
* Parents can order only once the school turns ordering on, and only while it collects through a provider.
* An order with NOTHING paid towards it is cancelled after `PAY_WITHIN_DAYS` days, so its held items go back on the shelf; the family is
  reminded the day before. An order partly paid is never cancelled this way: the family is paying.
"""

import uuid
from datetime import datetime, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.receivables.models import Family
from apps.students.models import GuardianLink, StudentStatus
from apps.sync.models import SyncRecord

from . import ledger
from .constants import FAMILY_ACCOUNT, MAX_NOTE, MAX_SALE_ITEMS, STORE_ITEM, STORE_SALE
from .handlers import adjust_stock
from .ledger import N, StoreRefused
from .models import ChargeStatus, OrderStatus, StoreOrder, StoreSettings, StoreSettlement

#: The most of any one item a parent can order at once.
MAX_ORDER_QUANTITY = 100

KIND_PLACED = "store_order_placed"
KIND_PAID = "store_order_paid"
KIND_COLLECTED = "store_order_collected"
KIND_CANCELLED = "store_order_cancelled"
KIND_REMINDER = "store_order_reminder"

#: An order with nothing paid towards it is cancelled this many days after it was placed (the user's choice, 2026-12-21).
PAY_WITHIN_DAYS = 7
EXPIRED_REASON = f"Not paid within {PAY_WITHIN_DAYS} days"

#: What the Finance Office can filter its orders by.
STAFF_STATES = ("open", "ready", "awaiting_payment", "collected", "cancelled", "all")


# -- whether parents can order -----------------------------------------------------------------------------------


def settings_for(school) -> StoreSettings:
    return StoreSettings.objects.filter(school=school).first() or StoreSettings(school=school)


@transaction.atomic
def set_parents_can_order(actor, value) -> StoreSettings:
    """Turn ordering in the app on or off. Turning it off stops new orders; orders already placed carry on."""
    ledger._require(actor, actor.school if actor else None)
    if not isinstance(value, bool):
        raise StoreRefused("Say whether parents can order: true or false.", "invalid_setting")
    row, _ = StoreSettings.objects.select_for_update().get_or_create(school=actor.school)
    if row.parents_can_order != value:
        row.parents_can_order, row.updated_by = value, actor
        row.save()
        ledger._audit(actor.school, "store_ordering_turned_on" if value else "store_ordering_turned_off", actor)
    return row


def closed_reason(school) -> str:
    """Why parents cannot order right now, or "" when they can."""
    from .accounts import active_connection

    if not settings_for(school).parents_can_order:
        return "The school is not taking store orders in the app yet. Please ask the Finance Office."
    if _plan_locked(school):
        return "Ordering in the app is paused until the school renews its SkulGen plan. You can still buy at the school."
    if active_connection(school) is None:
        return "The school cannot take payment for store orders right now. Please ask the Finance Office."
    return ""


def _plan_locked(school) -> bool:
    """Parents ordering in the app needs a paid SkulGen plan once the school's free start is over (when SkulGen has the locks on)."""
    from rest_framework.exceptions import PermissionDenied

    from apps.billing.premium_access import PARENT_STORE_ORDERING, enforce_premium

    try:
        enforce_premium(school, code=PARENT_STORE_ORDERING)
    except PermissionDenied:
        return True
    return False


# -- whose children, which families ------------------------------------------------------------------------------


def own_students(parent) -> list:
    """The parent's own children at the school now."""
    links = GuardianLink.objects.select_related("student").filter(account_user=parent.user, student__school=parent.school)
    students = {link.student.id: link.student for link in links if link.student.status == StudentStatus.ACTIVE}
    return sorted(students.values(), key=lambda s: (s.first_name.lower(), s.surname.lower(), s.student_code))


def parent_families(parent) -> list[Family]:
    """The families the parent's children belong to - the ones whose store account they pay into."""
    linked = GuardianLink.objects.filter(account_user=parent.user, student__school=parent.school).values_list("student_id", flat=True)
    return list(
        Family.objects.filter(school=parent.school, members__student_id__in=set(linked), members__is_active=True).distinct().order_by("display_name")
    )


def class_name(student) -> str:
    from apps.students.models import EnrollmentStatus

    current = student.enrollments.filter(status=EnrollmentStatus.ACTIVE).order_by("-started_at", "-id").first()
    return current.class_name if current else ""


def _own_student(parent, student_code):
    code = str(student_code or "").strip()
    link = GuardianLink.objects.select_related("student").filter(
        account_user=parent.user, student__school=parent.school, student__student_code=code,
    ).first() if code else None
    if link is None:
        raise StoreRefused("Choose one of your own children for this order.", "not_your_child")
    if link.student.status != StudentStatus.ACTIVE:
        raise StoreRefused(f"{link.student.full_name} is not at the school now, so nothing can be ordered for them.", "student_not_active")
    return link.student


# -- placing an order ---------------------------------------------------------------------------------------------


def _quantity(value) -> int:
    if isinstance(value, bool):
        raise StoreRefused("Enter how many of each item, as a whole number.", "invalid_quantity")
    try:
        quantity = int(str(value).strip())
    except (TypeError, ValueError):
        raise StoreRefused("Enter how many of each item, as a whole number.", "invalid_quantity")
    if not 1 <= quantity <= MAX_ORDER_QUANTITY:
        raise StoreRefused(f"Order between 1 and {MAX_ORDER_QUANTITY} of each item.", "invalid_quantity")
    return quantity


def _wanted(items) -> list[tuple[str, int]]:
    if not isinstance(items, list) or not items:
        raise StoreRefused("Add at least one item to the order.", "empty_order")
    merged: dict[str, int] = {}
    for raw in items:
        if not isinstance(raw, dict) or not str(raw.get("itemId") or "").strip():
            raise StoreRefused("Every line of the order must be an item from the store.", "invalid_order")
        item_id = str(raw["itemId"]).strip()[:64]
        merged[item_id] = merged.get(item_id, 0) + _quantity(raw.get("quantity"))
    if len(merged) > MAX_SALE_ITEMS:
        raise StoreRefused(f"Order at most {MAX_SALE_ITEMS} different items at once.", "invalid_order")
    if any(quantity > MAX_ORDER_QUANTITY for quantity in merged.values()):
        raise StoreRefused(f"Order between 1 and {MAX_ORDER_QUANTITY} of each item.", "invalid_quantity")
    return list(merged.items())


def _priced(school, wanted) -> list[dict]:
    records = {
        r.entity_id: r
        for r in SyncRecord.objects.filter(school=school, entity_type=STORE_ITEM, entity_id__in=[i for i, _ in wanted], deleted=False)
    }
    lines = []
    for item_id, quantity in wanted:
        record = records.get(item_id)
        price = int((record.payload.get("price") or 0) if record else 0)
        if record is None or price <= 0:
            raise StoreRefused("One of these items is no longer in the store. Refresh the list and try again.", "item_gone")
        lines.append({"itemId": item_id, "itemName": record.payload.get("name", ""), "quantity": quantity, "unitPrice": price})
    return lines


def describe(lines) -> str:
    return ", ".join(f"{line['quantity']} x {line['itemName']}" for line in lines)


def place(parent, *, student_code, items, note="", request_id="") -> StoreOrder:
    """A parent orders store items for one of their own children. The family's store account is charged now and the items are held."""
    school = parent.school
    request_id = str(request_id or "").strip()[:64]
    if request_id:
        already = _same_request(parent, request_id)
        if already is not None:
            return already
    reason = closed_reason(school)
    if reason:
        raise StoreRefused(reason, "ordering_closed")
    student = _own_student(parent, student_code)
    wanted = _wanted(items)
    note = " ".join(str(note or "").split())[:MAX_NOTE]
    try:
        with transaction.atomic():
            # One order at a time per school, so order numbers never repeat and two parents never both get the last item.
            if not StoreSettings.objects.select_for_update().get(school=school).parents_can_order:
                raise StoreRefused(closed_reason(school), "ordering_closed")
            family = ledger.family_for_purchase(school, student, actor=parent)
            lines = _priced(school, wanted)
            adjust_stock(school, lines, sign=-1)
            order_id = uuid.uuid4()
            number = f"ORD-{StoreOrder.objects.filter(school=school).count() + 1:06d}"
            sale_id = f"ORDER-{order_id.hex}"
            amount = sum(line["unitPrice"] * line["quantity"] for line in lines) * N
            charge = ledger.put_on_account(
                family=family, student=student, sale_id=sale_id, receipt_number=number, description=describe(lines), amount_minor=amount,
                actor=parent,
            )
            order = StoreOrder.objects.create(
                id=order_id, school=school, family=family, student=student, number=number, sale_id=sale_id, lines=lines, amount_minor=amount,
                charge=charge, note=note, request_id=request_id, placed_by=parent,
            )
            ledger._audit(school, "store_order_placed", parent, order=str(order.id), number=number, family=str(family.id), amount_minor=amount)
            transaction.on_commit(lambda: _tell_placed(order.id))
    except IntegrityError:
        already = _same_request(parent, request_id) if request_id else None
        if already is None:
            raise
        return already
    return order


def _same_request(parent, request_id) -> StoreOrder | None:
    existing = StoreOrder.objects.filter(school=parent.school, request_id=request_id).first()
    if existing is not None and existing.placed_by_id != parent.id:
        raise StoreRefused("That order could not be placed. Please try again.", "duplicate_request")
    return existing


# -- the Finance Office -------------------------------------------------------------------------------------------


def _staff_order(actor, order_id) -> StoreOrder:
    ledger._require(actor, actor.school if actor else None)
    order = StoreOrder.objects.select_for_update().filter(school=actor.school, id=order_id).first()
    if order is None:
        raise StoreRefused("That order was not found.", "not_found")
    ledger.on_campus(actor, order.family_id)
    return order


def _still_open(order) -> None:
    if order.status == OrderStatus.COLLECTED:
        raise StoreRefused(f"Order {order.number} has already been collected.", "not_open")
    if order.status == OrderStatus.CANCELLED:
        raise StoreRefused(f"Order {order.number} was cancelled.", "not_open")


@transaction.atomic
def hand_over(actor, order_id) -> StoreOrder:
    """The family collects a paid order. Refused until it is fully paid: pay first, then collect."""
    order = _staff_order(actor, order_id)
    _still_open(order)
    ledger._lock(order.family)
    charge = type(order.charge).objects.select_for_update().get(pk=order.charge_id)
    if charge.status != ChargeStatus.PAID:
        owed = ledger.outstanding(charge)
        raise StoreRefused(
            f"Order {order.number} is not paid yet: \u20a6{owed // N:,} is still owed. The family pays into its store account, or you can "
            "take the payment at the counter first.",
            "not_paid",
        )
    now = timezone.now()
    receipt = f"STR-{SyncRecord.objects.filter(school=order.school, entity_type=STORE_SALE).count() + 1:06d}"
    SyncRecord.objects.create(
        school=order.school, entity_type=STORE_SALE, entity_id=order.sale_id, updated_by=actor,
        payload={
            "id": order.sale_id, "receiptNumber": receipt, "studentId": order.student.student_code, "studentName": order.student.full_name,
            "className": class_name(order.student), "items": order.lines, "amount": order.amount_minor // N, "method": FAMILY_ACCOUNT,
            "reference": "", "soldAt": now.isoformat(), "recordedBy": str(actor.id), "note": f"Parent's order {order.number}"[:MAX_NOTE],
            "voidedReason": "", "familyId": str(order.family_id), "familyName": order.family.display_name, "orderNumber": order.number,
        },
    )
    order.status, order.collected_at, order.collected_by, order.receipt_number = OrderStatus.COLLECTED, now, actor, receipt
    order.save(update_fields=["status", "collected_at", "collected_by", "receipt_number"])
    ledger._audit(order.school, "store_order_collected", actor, order=str(order.id), number=order.number, receipt=receipt)
    order_pk = order.id
    transaction.on_commit(lambda: _tell_family(order_pk, KIND_COLLECTED))
    return order


def _cancel(order, *, actor, reason) -> None:
    adjust_stock(order.school, order.lines, sign=1)
    ledger.void_for_sale(order.school, order.sale_id, reason=reason, actor=actor)
    order.status, order.cancelled_at, order.cancelled_by, order.cancel_reason = OrderStatus.CANCELLED, timezone.now(), actor, reason[:300]
    order.save(update_fields=["status", "cancelled_at", "cancelled_by", "cancel_reason"])
    ledger._audit(order.school, "store_order_cancelled", actor, order=str(order.id), number=order.number, reason=reason)


@transaction.atomic
def cancel_by_school(actor, order_id, *, reason) -> StoreOrder:
    """The Finance Office cancels an order not yet collected. Its items go back on the shelf; anything paid becomes store credit."""
    order = _staff_order(actor, order_id)
    reason = " ".join(str(reason or "").split())[:300]
    if not reason:
        raise StoreRefused("Say why the order is being cancelled: the family is told.", "reason_required")
    _still_open(order)
    ledger._lock(order.family)
    _cancel(order, actor=actor, reason=reason)
    order_pk = order.id
    transaction.on_commit(lambda: _tell_family(order_pk, KIND_CANCELLED))
    return order


@transaction.atomic
def cancel_by_parent(parent, order_id) -> StoreOrder:
    """A parent cancels their own family's order while nothing has been paid towards it."""
    ids = [f.id for f in parent_families(parent)]
    order = StoreOrder.objects.select_for_update().filter(school=parent.school, id=order_id, family_id__in=ids).first()
    if order is None:
        raise StoreRefused("That order was not found.", "not_found")
    _still_open(order)
    ledger._lock(order.family)
    if ledger.paid(order.charge) > 0:
        raise StoreRefused(
            "Something has already been paid towards this order, so only the school can cancel it now. Please ask the Finance Office: "
            "what you paid becomes store credit for your next purchase.",
            "already_paid",
        )
    _cancel(order, actor=parent, reason="Cancelled by the parent")
    order_pk = order.id
    transaction.on_commit(lambda: _tell_finance(order_pk, KIND_CANCELLED))
    return order


# -- telling people -----------------------------------------------------------------------------------------------


def _load(order_id) -> StoreOrder | None:
    return StoreOrder.objects.select_related("student", "family", "school", "charge").filter(id=order_id).first()


def _send(recipients, kind, title, message, order) -> None:
    from apps.notifications.services import notify_many

    if recipients:
        notify_many(recipients, kind, title, message, {"orderId": str(order.id), "orderNumber": order.number, "familyId": str(order.family_id)})


def _tell_finance(order_id, kind) -> None:
    from apps.receivables.notifications import finance_recipients

    order = _load(order_id)
    if order is None:
        return
    what = f"{order.number} for {order.student.full_name} ({describe(order.lines)})"
    if kind == KIND_PLACED:
        if order.charge.status == ChargeStatus.PAID:
            return  # store credit paid it as it was placed: "paid, ready to hand over" says all there is to say
        title, message = f"New store order {order.number}", (
            f"{what} was ordered in the app. Its items are held for the family; hand it over once the family has paid "
            f"\u20a6{order.amount_minor // N:,}."
        )
    elif kind == KIND_PAID:
        title, message = f"Store order {order.number} is paid", f"{what} is paid and ready to hand over."
    elif order.cancelled_by_id is None:
        title, message = f"Store order {order.number} was cancelled", f"{what} was not paid within {PAY_WITHIN_DAYS} days, so it was cancelled. Its items are back in stock."
    else:
        title, message = f"Store order {order.number} was cancelled", f"The family cancelled {what}. Its items are back in stock."
    _send(finance_recipients(order.school), kind, title, message, order)


def _tell_family(order_id, kind) -> None:
    from apps.receivables.notifications import parent_recipients

    order = _load(order_id)
    if order is None:
        return
    what = f"Your order {order.number} for {order.student.full_name} ({describe(order.lines)})"
    if kind == KIND_PAID:
        title, message = f"Order {order.number} is paid", f"{what} is paid. Collect it from the school's Finance Office."
    elif kind == KIND_COLLECTED:
        title, message = f"Order {order.number} collected", f"{what} has been collected from the school store."
    elif kind == KIND_REMINDER:
        title, message = f"Order {order.number}: please pay by {_day(pay_by(order))}", (
            f"{what} is not paid yet. Pay \u20a6{order.amount_minor // N:,} into your store account by {_day(pay_by(order))}, or the order "
            "will be cancelled and its items go back to the school store."
        )
    elif order.cancelled_by_id is None:
        title, message = f"Order {order.number} was cancelled", (
            f"{what} was not paid within {PAY_WITHIN_DAYS} days, so it was cancelled and its items went back to the school store. "
            "You can order again from the School store."
        )
    else:
        paid = ledger.paid(order.charge)
        title, message = f"Order {order.number} was cancelled", (
            f"The school cancelled {what[0].lower() + what[1:]}: {order.cancel_reason}"
            + (f" The \u20a6{paid // N:,} you paid is now store credit, used for your next store purchase or refunded by the school." if paid else "")
        )
    _send(parent_recipients(order.family), kind, title, message, order)


def _tell_placed(order_id) -> None:
    _tell_finance(order_id, KIND_PLACED)


def charge_paid(charge_id) -> None:
    """A store charge has just been paid in full. If it is a parent's order, the order is ready to collect: tell the family and the
    Finance Office."""
    order = StoreOrder.objects.filter(charge_id=charge_id, status=OrderStatus.OPEN).only("id").first()
    if order is None:
        return
    _tell_family(order.id, KIND_PAID)
    _tell_finance(order.id, KIND_PAID)


# -- unpaid orders run out -----------------------------------------------------------------------------------------


def pay_by(order) -> datetime:
    """When an order with nothing paid towards it is cancelled."""
    return order.placed_at + timedelta(days=PAY_WITHIN_DAYS)


def _day(moment) -> str:
    local = timezone.localtime(moment)
    return f"{local.day} {local:%b}"


def _unpaid(queryset):
    """Open orders with not a kobo paid towards them."""
    return queryset.filter(status=OrderStatus.OPEN, charge__status=ChargeStatus.OPEN, charge__settlements__isnull=True)


def expire_unpaid(now=None, *, limit: int = 200) -> int:
    """Remind families whose unpaid order is cancelled tomorrow, and cancel the unpaid orders whose time is up: their items go back on
    the shelf. Run by the collection worker every round; cheap when there is nothing to do. Returns how many orders were cancelled."""
    now = now or timezone.now()
    cutoff = now - timedelta(days=PAY_WITHIN_DAYS)
    due_soon = _unpaid(StoreOrder.objects.filter(reminded_at__isnull=True, placed_at__lte=now - timedelta(days=PAY_WITHIN_DAYS - 1), placed_at__gt=cutoff))
    for order_id in due_soon.values_list("id", flat=True)[:limit]:
        _remind(order_id, now)
    cancelled = 0
    for order_id in _unpaid(StoreOrder.objects.filter(placed_at__lte=cutoff)).values_list("id", flat=True)[:limit]:
        cancelled += _expire(order_id, now)
    return cancelled


@transaction.atomic
def _remind(order_id, now) -> None:
    order = _unpaid(StoreOrder.objects.select_for_update().filter(id=order_id, reminded_at__isnull=True)).first()
    if order is None:
        return
    order.reminded_at = now
    order.save(update_fields=["reminded_at"])
    transaction.on_commit(lambda: _tell_family(order_id, KIND_REMINDER))


@transaction.atomic
def _expire(order_id, now) -> bool:
    order = StoreOrder.objects.select_for_update().filter(id=order_id, status=OrderStatus.OPEN).first()
    if order is None:
        return False
    ledger._lock(order.family)
    charge = type(order.charge).objects.select_for_update().get(pk=order.charge_id)
    # Looked at again under the locks: a payment that arrived a moment ago keeps the order.
    if charge.status != ChargeStatus.OPEN or ledger.paid(charge) > 0 or pay_by(order) > now:
        return False
    _cancel(order, actor=None, reason=EXPIRED_REASON)
    transaction.on_commit(lambda: (_tell_family(order_id, KIND_CANCELLED), _tell_finance(order_id, KIND_CANCELLED)))
    return True


# -- what is shown ------------------------------------------------------------------------------------------------


def _paid_by(orders) -> dict:
    return {
        row["charge_id"]: row["total"]
        for row in StoreSettlement.objects.filter(charge_id__in=[o.charge_id for o in orders]).values("charge_id").annotate(total=Sum("amount_minor"))
    }


def state_of(order, charge_status) -> tuple[str, str]:
    if order.status == OrderStatus.CANCELLED:
        return "cancelled", "Cancelled"
    if order.status == OrderStatus.COLLECTED:
        return ("returned", "Returned") if charge_status == ChargeStatus.VOID else ("collected", "Collected")
    if charge_status == ChargeStatus.PAID:
        return "ready", "Paid, ready to collect"
    return "awaiting_payment", "Waiting for payment"


def order_row(order, paid_minor: int, *, staff: bool) -> dict:
    charge = order.charge
    paid_minor = min(paid_minor, order.amount_minor)
    state, label = state_of(order, charge.status)
    owed = 0 if charge.status == ChargeStatus.VOID or order.status == OrderStatus.CANCELLED else max(order.amount_minor - paid_minor, 0)
    row = {
        "id": str(order.id), "number": order.number, "state": state, "stateLabel": label,
        "studentId": order.student.student_code, "studentName": order.student.full_name,
        "familyId": str(order.family_id), "familyName": order.family.display_name,
        "lines": order.lines, "amountMinor": order.amount_minor, "paidMinor": paid_minor, "outstandingMinor": owed,
        "note": order.note, "placedAt": order.placed_at.isoformat(), "receiptNumber": order.receipt_number,
        "collectedAt": order.collected_at.isoformat() if order.collected_at else None,
        "cancelledAt": order.cancelled_at.isoformat() if order.cancelled_at else None, "cancelReason": order.cancel_reason,
        "canCancel": state in ("awaiting_payment", "ready") if staff else (state == "awaiting_payment" and paid_minor == 0),
        # Only an order with nothing paid runs out.
        "payBy": pay_by(order).isoformat() if state == "awaiting_payment" and paid_minor == 0 else None,
    }
    if staff:
        row["chargeId"] = str(order.charge_id)
        row["canHandOver"] = state == "ready"
    return row


def rows(orders, *, staff: bool) -> list[dict]:
    orders = list(orders)
    paid_by = _paid_by(orders)
    return [order_row(o, paid_by.get(o.charge_id, 0), staff=staff) for o in orders]


def _with_related(queryset):
    return queryset.select_related("student", "family", "charge")


def held(school) -> dict[str, int]:
    """How many of each item are held for orders not yet collected (already off the item's stock)."""
    totals: dict[str, int] = {}
    for lines in StoreOrder.objects.filter(school=school, status=OrderStatus.OPEN).values_list("lines", flat=True):
        for line in lines:
            totals[line["itemId"]] = totals.get(line["itemId"], 0) + int(line["quantity"])
    return totals


def staff_list(school, *, state: str = "open", limit: int = 50, offset: int = 0, families=None) -> dict:
    """`families`, when given, narrows the orders to those families' (one campus's - apps.owner.jobs.campus)."""
    if state not in STAFF_STATES:
        raise StoreRefused(f"Choose which orders to show: {', '.join(STAFF_STATES)}.", "invalid_state")
    base = StoreOrder.objects.filter(school=school)
    if families is not None:
        base = base.filter(family_id__in=families)
    open_orders = base.filter(status=OrderStatus.OPEN)
    chosen = {
        "open": open_orders,
        "ready": open_orders.filter(charge__status=ChargeStatus.PAID),
        "awaiting_payment": open_orders.exclude(charge__status=ChargeStatus.PAID),
        "collected": base.filter(status=OrderStatus.COLLECTED),
        "cancelled": base.filter(status=OrderStatus.CANCELLED),
        "all": base,
    }[state]
    if state == "open":
        chosen = chosen.order_by("placed_at", "id")  # oldest first: the ones waiting longest
    return {
        "orders": rows(_with_related(chosen)[offset:offset + limit], staff=True),
        "count": chosen.count(),
        "readyCount": open_orders.filter(charge__status=ChargeStatus.PAID).count(),
        "awaitingPaymentCount": open_orders.exclude(charge__status=ChargeStatus.PAID).count(),
        "held": held(school),
        "parentsCanOrder": settings_for(school).parents_can_order,
        "closedReason": closed_reason(school),
    }


def shop(parent) -> dict:
    """What a parent sees: whether they can order, what the store has, their children, their family's orders, and the store account(s)
    to pay into."""
    school = parent.school
    reason = closed_reason(school)
    items = []
    if not reason:
        for record in SyncRecord.objects.filter(school=school, entity_type=STORE_ITEM, deleted=False):
            price = int(record.payload.get("price") or 0)
            if price > 0:
                items.append({"id": record.entity_id, "name": record.payload.get("name", ""), "price": price,
                              "available": max(int(record.payload.get("stock") or 0), 0)})
        items.sort(key=lambda i: (i["name"].lower(), i["id"]))
    families = parent_families(parent)
    orders = _with_related(StoreOrder.objects.filter(school=school, family__in=families))[:50]
    return {
        "open": not reason, "closedReason": reason, "items": items,
        "children": [{"studentId": s.student_code, "name": s.full_name, "className": class_name(s)} for s in own_students(parent)],
        "orders": rows(orders, staff=False),
        "families": [{"id": str(f.id), "displayName": f.display_name, "store": ledger.statement(f, limit=0)} for f in families],
        "maxQuantity": MAX_ORDER_QUANTITY,
        "payWithinDays": PAY_WITHIN_DAYS,
    }
