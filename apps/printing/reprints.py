"""Reprints (print.md 6): a new order linked to the one it reprints, with a reason.

Who pays, decided on 1 January 2027:
- The printer made a mistake, or it was damaged in delivery: free to the school, delivery too. SkulGen recovers the
  cost from the printer outside SkulGen. Only SkulGen staff make these, in the console: the school reports a problem,
  and SkulGen answers it and makes the reprint.
- The school made a mistake: the school pays the normal price, as for a new order, and its package for the term
  counts as for any order. The school makes these itself.

A reprint starts as a draft of the same product, term, classes and choices, holding only the pupils chosen (or, for
blank or extra sheets, the number chosen: a free one at most as many as the order had). It is checked, sent and
approved like any order, so the school sees the files first, and a free one is confirmed as soon as it is approved.
Pupils not chosen are not in it at all; its classes and choices stay those of the order it reprints.
"""

from django.db import transaction
from rest_framework.exceptions import NotFound, PermissionDenied

from apps.core.errors import Rejected
from apps.core.validation import text
from apps.schools.models import Membership, Role

from . import access, checks, states
from .constants import MAX_NOTE, MAX_REQUEST_ID, MAX_SHEET_QUANTITY, SHEET_NAMED, ReprintReason, State
from .models import PrintOrder, PrintSchoolSetting

FREE = frozenset({ReprintReason.PRINTER_ERROR, ReprintReason.DELIVERY_DAMAGE})
#: An order that has arrived (or whose problem is being looked at) may be reprinted.
FROM_STATES = (State.DELIVERED, State.CLOSED, State.DISPUTED)
MAX_PUPILS = 2000

#: What a reprint copies from the order it reprints.
_COPIED = ("product", "options", "options_key", "term_id", "term_name", "session_name", "term_ends_on", "classes",
           "sheet_kind", "sheet_section", "sheet_subject", "sheet_per_subject", "sheet_copies")


def is_free(order: PrintOrder) -> bool:
    return order.reprint_reason in FREE


def may_reprint(order: PrintOrder) -> bool:
    return order.state in FROM_STATES and order.product.is_active


def _chosen(original: PrintOrder, body: dict) -> list[str]:
    raw = body.get("studentIds")
    if not isinstance(raw, list) or not raw or len(raw) > MAX_PUPILS:
        raise Rejected("Choose the pupils to reprint.")
    printed = set(checks.printed(original).values_list("student_id", flat=True))
    chosen = list(dict.fromkeys(str(value) for value in raw))
    if any(student_id not in printed for student_id in chosen):
        raise Rejected("Choose only pupils the order printed.")
    return chosen


def _quantity(original: PrintOrder, body: dict, free: bool) -> int:
    top = original.quantity if free else MAX_SHEET_QUANTITY
    try:
        quantity = int(str(body.get("quantity", "")).strip())
    except ValueError:
        quantity = 0
    if not 1 <= quantity <= top:
        raise Rejected(f"Say how many to reprint (1 to {top:,}).")
    return quantity


def _make(original: PrintOrder, *, membership, reason: str, body: dict, request_id: str, staff_user=None) -> PrintOrder:
    if not may_reprint(original):
        raise Rejected("Only an order that has arrived can be reprinted.")
    setting = PrintSchoolSetting.objects.select_for_update().get(school=original.school)
    earlier = PrintOrder.objects.filter(school=original.school, request_id=request_id).first()
    if earlier is not None:
        if earlier.reprint_of_id != original.id:
            raise Rejected("That request was used for another order.")
        return earlier
    free = reason in FREE
    by_number = bool(original.sheet_kind) and original.sheet_kind != SHEET_NAMED
    chosen = [] if by_number else _chosen(original, body)
    order = PrintOrder.objects.create(
        school=original.school, reference=f"PR-{setting.next_number:05d}", request_id=request_id,
        created_by=membership, rush=False, note=text(body, "note", max_len=MAX_NOTE, required=False),
        reprint_of=original, reprint_reason=reason, reprint_pupils=chosen,
        quantity=_quantity(original, body, free) if by_number else 0,
        **{field: getattr(original, field) for field in _COPIED},
    )
    setting.next_number += 1
    setting.save(update_fields=["next_number"])
    checks.refresh(order, membership)
    detail = {"reprintOf": original.reference, "reason": reason, "free": free}
    states.record(order, "created", actor=None if staff_user else membership, staff_user=staff_user, detail=detail)
    states.record(original, "reprint_made", actor=None if staff_user else membership, staff_user=staff_user,
                  detail={"reference": order.reference, "reason": reason, "free": free})
    return order


@transaction.atomic
def school_reprint(membership, order_id, body: dict) -> PrintOrder:
    """The school reprints what it got wrong itself, and pays as for a new order: {requestId, studentIds | quantity,
    note?}. A mistake of the printer's, or damage on the way, is a problem to report: SkulGen reprints those free."""
    if not access.may_prepare(membership):
        raise PermissionDenied("You may follow this school's print orders, but not prepare them.")
    original = PrintOrder.objects.select_for_update().select_related("product").filter(
        school=membership.school, id=order_id).first()
    if original is None or not access.sees_order(membership, original):
        raise NotFound("There is no such order here.")
    return _make(original, membership=membership, reason=ReprintReason.SCHOOL_ERROR, body=body,
                 request_id=text(body, "requestId", max_len=MAX_REQUEST_ID))


@transaction.atomic
def staff_reprint(staff_user, order_id, body: dict) -> PrintOrder:
    """SkulGen makes a reprint for the school, free when the printer or the delivery was at fault: {requestId,
    reason, studentIds | quantity, note?}. The school checks and approves it as usual; it is in the school's name of
    whoever made the order it reprints."""
    access.require_staff(staff_user)
    original = PrintOrder.objects.select_for_update().select_related("product", "created_by").filter(
        id=order_id).first()
    if original is None:
        raise NotFound("There is no such order.")
    reason = body.get("reason")
    if reason not in ReprintReason.values:
        raise Rejected("Choose why it is reprinted.")
    if not access.enabled(original.school):
        raise Rejected("SkulGen Print is switched off for this school, so it would not see the reprint. Switch it on "
                       "first.")
    return _make(original, membership=_in_whose_name(original), reason=reason, body=body, staff_user=staff_user,
                 request_id=text(body, "requestId", max_len=MAX_REQUEST_ID))


def _in_whose_name(original: PrintOrder):
    """Whoever made the order reprinted, while they still prepare the school's orders; otherwise the owner, who sees
    every class."""
    made_by = original.created_by
    if made_by.is_active and access.may_prepare(made_by):
        return made_by
    owner = Membership.objects.filter(school=original.school, role=Role.PROPRIETOR, is_active=True) \
        .select_related("school", "user").order_by("created_at").first()
    if owner is None:
        raise Rejected("Whoever made this order no longer prepares the school's orders, and the school has no owner "
                       "in SkulGen to make the reprint in the name of.")
    return owner


def limit(order: PrintOrder) -> None:
    """Keep only the pupils chosen for a reprint (the check reads the classes' whole rosters). A chosen pupil who has
    left the classes since is not in it either."""
    if order.reprint_of_id is None or not order.reprint_pupils:
        return
    order.items.exclude(student_id__in=order.reprint_pupils).delete()
    order.quantity = checks.count(order)
    order.save(update_fields=["quantity", "updated_at"])


def view(order: PrintOrder) -> dict | None:
    """The order it reprints, for the school."""
    if order.reprint_of_id is None:
        return None
    original = order.reprint_of
    return {"of": {"id": str(original.id), "reference": original.reference}, "reason": order.reprint_reason,
            "reasonLabel": ReprintReason(order.reprint_reason).label, "free": is_free(order)}


def reprints_of(order: PrintOrder) -> list[dict]:
    return [{"id": str(found.id), "reference": found.reference, "state": found.state,
             "stateLabel": State(found.state).label, "free": is_free(found)}
            for found in order.reprints.order_by("created_at")]
