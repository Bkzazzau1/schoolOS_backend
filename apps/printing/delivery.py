"""After an order goes out (print.md 6; step 8), and what SkulGen staff do with an order besides payments and printers.

The school:
- confirms it arrived (`confirm_delivery`), or reports a problem with what came (`report_problem`): some missing,
  damaged, wrong, or nothing arrived, with a photo if it likes. Whoever prepares or approves the school's orders may
  do either.

SkulGen staff (the console):
- answer a problem, saying what they did, which closes the order (`resolve_problem`). A reprint is a new order,
  which comes with its own step (who pays for one is still to be decided, print.md 13);
- mark an order delivered for a school that told them by phone (`mark_delivered`), and close a delivered one
  (`close`);
- put an order on hold and send it back to where it was (`hold`, `release`), or cancel it at any time before it is
  closed (`staff_cancel`). Money already paid is recorded for SkulGen to return.
"""

import uuid

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.core.errors import Rejected
from apps.core.validation import text
from apps.media.constants import Status as MediaStatus
from apps.media.models import MediaAsset

from . import access, states
from .constants import (
    MAX_DISPUTE, MAX_REASON, OPEN_JOB_STATUSES, PHOTO_TYPES, PROBLEM_PHOTO_CATEGORY, PROBLEM_PHOTO_OWNER, DisputeKind,
    DisputeOutcome, DisputeStatus, PaymentMethod, PaymentStatus, PrinterJobStatus, State,
)
from .models import PrintDispute, PrintOrder
from .production import locked_order
from .services import Refused, locked


def _follows(membership) -> None:
    if not access.may_see_contents(membership):
        raise PermissionDenied("Only whoever prepares or approves the school's print orders does this.")


# -- the school -----------------------------------------------------------------------------------------------


@transaction.atomic
def confirm_delivery(membership, order_id, body: dict) -> PrintOrder:
    order = locked(membership.school, order_id)
    _follows(membership)
    if order.state != State.DISPATCHED:
        raise Rejected("Only an order on its way can be confirmed as delivered.")
    states.move(order, State.DELIVERED, by=states.SCHOOL, action="delivered", actor=membership,
                reason=text(body, "note", max_len=MAX_REASON, required=False))
    return order


@transaction.atomic
def _photo(order: PrintOrder, body: dict) -> MediaAsset | None:
    """The photo sent with the problem: uploaded for this order first (`ownerType` print_order_problem)."""
    raw = text(body, "photoAssetId", max_len=64, required=False)
    if not raw:
        return None
    try:
        asset_id = uuid.UUID(raw)
    except ValueError:
        raise Rejected("There is no such photo for this order. Upload it first.")
    asset = MediaAsset.objects.filter(
        id=asset_id, school=order.school, owner_type=PROBLEM_PHOTO_OWNER, owner_id=str(order.id),
        category=PROBLEM_PHOTO_CATEGORY, deleted_at__isnull=True,
    ).first()
    if asset is None:
        raise Rejected("There is no such photo for this order. Upload it first.")
    if asset.status not in (MediaStatus.VERIFIED, MediaStatus.AVAILABLE):
        raise Refused("photo_not_ready", "The photo is still being checked. Try again in a moment.")
    if asset.mime_type not in PHOTO_TYPES:
        raise Rejected("Send the photo as a JPEG or PNG.")
    if PrintDispute.objects.filter(photo=asset).exists():
        raise Rejected("That photo was already sent with another problem.")
    return asset


def report_problem(membership, order_id, body: dict) -> PrintOrder:
    """{kind: missing | damaged | wrong | late | other, description, photoAssetId?}."""
    order = locked(membership.school, order_id)
    _follows(membership)
    if order.state not in (State.DISPATCHED, State.DELIVERED):
        raise Rejected("A problem is reported once the order has been sent out.")
    kind = body.get("kind")
    if kind not in DisputeKind.values:
        raise Rejected("Choose what went wrong.")
    description = text(body, "description", max_len=MAX_DISPUTE, required=False)
    if not description:
        raise Rejected("Say what went wrong, so SkulGen can put it right.")
    photo = _photo(order, body)
    PrintDispute.objects.create(order=order, kind=kind, description=description, photo=photo, raised_by=membership)
    states.move(order, State.DISPUTED, by=states.SCHOOL, action="problem_reported", actor=membership,
                reason=description[:MAX_REASON], detail={"kind": kind, "photo": photo is not None})
    return order


def open_problem(order: PrintOrder) -> PrintDispute | None:
    return order.disputes.filter(status=DisputeStatus.OPEN).first()


# -- SkulGen staff --------------------------------------------------------------------------------------------


def _reason(reason: str, what: str) -> str:
    reason = " ".join(str(reason or "").split())
    if not reason:
        raise Rejected(what)
    return reason[:MAX_REASON]


def _locked(order_id) -> PrintOrder:
    return locked_order(order_id)


def resolve_problem(staff_user, order_id, outcome: str, resolution: str) -> PrintOrder:
    access.require_staff(staff_user)
    if outcome not in DisputeOutcome.values:
        raise Rejected("Choose what SkulGen did about it.")
    resolution = str(resolution or "").strip()
    if not resolution:
        raise Rejected("Say what SkulGen did about it. The school sees this.")
    with transaction.atomic():
        order = _locked(order_id)
        dispute = order.disputes.select_for_update().filter(status=DisputeStatus.OPEN).first()
        if order.state != State.DISPUTED or dispute is None:
            raise Rejected("This order has no open problem.")
        dispute.status, dispute.outcome, dispute.resolution = DisputeStatus.RESOLVED, outcome, resolution[:MAX_DISPUTE]
        dispute.resolved_by, dispute.resolved_at = staff_user, timezone.now()
        dispute.save(update_fields=["status", "outcome", "resolution", "resolved_by", "resolved_at"])
        states.move(order, State.CLOSED, by=states.STAFF, action="problem_resolved", staff_user=staff_user,
                    reason=resolution[:MAX_REASON], detail={"outcome": outcome})
    return order


def mark_delivered(staff_user, order_id, note: str = "") -> PrintOrder:
    access.require_staff(staff_user)
    with transaction.atomic():
        order = _locked(order_id)
        if order.state != State.DISPATCHED:
            raise Rejected("Only an order on its way can be marked delivered.")
        states.move(order, State.DELIVERED, by=states.STAFF, action="delivered", staff_user=staff_user,
                    reason=" ".join(str(note or "").split())[:MAX_REASON])
    return order


def close(staff_user, order_id) -> PrintOrder:
    access.require_staff(staff_user)
    with transaction.atomic():
        order = _locked(order_id)
        if order.state != State.DELIVERED:
            raise Rejected("Only a delivered order is closed this way. A problem is closed by answering it.")
        states.move(order, State.CLOSED, by=states.STAFF, action="closed", staff_user=staff_user)
    return order


def hold(staff_user, order_id, reason: str) -> PrintOrder:
    access.require_staff(staff_user)
    reason = _reason(reason, "Say why the order is on hold.")
    with transaction.atomic():
        order = _locked(order_id)
        states.move(order, State.ON_HOLD, by=states.STAFF, action="held", staff_user=staff_user, reason=reason)
    return order


def release(staff_user, order_id) -> PrintOrder:
    access.require_staff(staff_user)
    with transaction.atomic():
        order = _locked(order_id)
        if order.state != State.ON_HOLD:
            raise Rejected("This order is not on hold.")
        states.move(order, order.held_from, by=states.STAFF, action="released", staff_user=staff_user)
    return order


def staff_cancel(staff_user, order_id, reason: str) -> PrintOrder:
    """Cancel, saying why. The printer's job ends and its files close; open checkouts close (one paid after all
    still counts, for SkulGen to return), and money already paid is recorded for SkulGen to return."""
    access.require_staff(staff_user)
    reason = _reason(reason, "Say why the order is cancelled.")
    with transaction.atomic():
        order = _locked(order_id)
        if not states.may_move(order, State.CANCELLED, states.STAFF):
            raise Rejected("This order can no longer be cancelled.")
        order.printer_jobs.filter(status__in=OPEN_JOB_STATUSES).update(
            status=PrinterJobStatus.WITHDRAWN, closed_reason=f"The order was cancelled: {reason}"[:300])
        order.payments.filter(method=PaymentMethod.PAYSTACK,
                              status__in=(PaymentStatus.INITIALIZED, PaymentStatus.PENDING)).update(
            status=PaymentStatus.CANCELLED, failure_message="Cancelled: the order was cancelled.",
            updated_at=timezone.now())
        states.move(order, State.CANCELLED, by=states.STAFF, action="cancelled", staff_user=staff_user, reason=reason,
                    detail={"paidMinor": order.paid_minor})
        if order.paid_minor > 0:
            states.record(order, "money_to_return", staff_user=staff_user, detail={"paidMinor": order.paid_minor})
    return order
