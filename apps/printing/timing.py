"""When an order should arrive, and SkulGen's order deadline for the term (print.md 6 "Deadlines").

- **The deadline.** SkulGen sets one number of days (`PrintServiceSetting.deadline_days`, in the console): an order
  for a term should be approved at least that many days before the school's term ends. One approved later is not
  refused: the school is told it may arrive after the term ends, and the console's board flags it
  ("after_deadline") until it is delivered. An order with no term (blank exam sheets) has no deadline.
- **The estimate.** Before a printer has it: the days to pay and give it to a printer (`HANDLING_DAYS`), then the
  printing in front of it and its own at the printers' daily capacity together, then the days on the road
  (`delivery_days`). Once a printer has it: the day it must go out by, then the road; once sent out: the day it went,
  then the road. No estimate without a printer with a daily capacity, once it has arrived, or while it is held.
"""

from datetime import date, timedelta
from math import ceil

from django.db.models import Sum
from django.utils import timezone

from .constants import State
from .models import PrintJob, PrintOrder, PrintPartner, PrintServiceSetting

#: Paying the deposit and giving the order to a printer, before printing starts.
HANDLING_DAYS = 2
#: States whose copies are still to be printed: the work in front of a new order.
_QUEUED = (State.CONFIRMED, State.ASSIGNED, State.IN_PRODUCTION)
_BEFORE_PRINTER = (State.DRAFT, State.AWAITING_APPROVAL, State.AWAITING_PAYMENT, State.CONFIRMED)
#: No estimate: it has arrived (or a problem with what came is open), it was cancelled, or SkulGen holds it.
_NO_ESTIMATE = (State.DELIVERED, State.CLOSED, State.CANCELLED, State.DISPUTED, State.ON_HOLD)


def setting() -> PrintServiceSetting:
    found, _ = PrintServiceSetting.objects.get_or_create(pk=1)
    return found


def order_by(order: PrintOrder, days: int | None = None) -> date | None:
    """The last day to approve it to be sure of it before the term ends."""
    if order.term_ends_on is None:
        return None
    return order.term_ends_on - timedelta(days=setting().deadline_days if days is None else days)


def after_deadline(order: PrintOrder, today: date | None = None) -> bool:
    """Approved after the deadline, or (not approved yet) past it now."""
    deadline = order_by(order)
    if deadline is None:
        return False
    when = timezone.localdate(order.approved_at) if order.approved_at else (today or timezone.localdate())
    return when > deadline


def _printing_days(quantity: int) -> int | None:
    capacity = PrintPartner.objects.filter(is_active=True).aggregate(n=Sum("daily_capacity"))["n"] or 0
    if capacity <= 0:
        return None
    waiting = PrintOrder.objects.filter(state__in=_QUEUED).aggregate(n=Sum("quantity"))["n"] or 0
    return max(1, ceil((waiting + max(quantity, 0)) / capacity))


def arrives_about(order: PrintOrder, today: date | None = None) -> date | None:
    today = today or timezone.localdate()
    if order.state in _NO_ESTIMATE:
        return None
    road = setting().delivery_days
    job = PrintJob.objects.filter(order=order).order_by("-assigned_at").first() \
        if order.state not in _BEFORE_PRINTER else None
    if order.state == State.DISPATCHED and job is not None and job.dispatched_at is not None:
        return timezone.localdate(job.dispatched_at) + timedelta(days=road)
    if job is not None:
        return max(job.due_on, today) + timedelta(days=road)
    days = _printing_days(order.quantity if order.state != State.CONFIRMED else 0)
    if days is None:
        return None
    handling = HANDLING_DAYS if order.state != State.CONFIRMED else 1
    return today + timedelta(days=handling + days + road)


def view(order: PrintOrder) -> dict:
    """For the school: when it should arrive, and the term's deadline."""
    arrives = arrives_about(order)
    deadline = order_by(order)
    return {
        "arrivesAbout": arrives.isoformat() if arrives else None,
        "termEndsOn": order.term_ends_on.isoformat() if order.term_ends_on else None,
        "orderBy": deadline.isoformat() if deadline else None,
        "afterDeadline": after_deadline(order),
        "mayArriveAfterTermEnds": bool(arrives and order.term_ends_on and arrives > order.term_ends_on),
    }
